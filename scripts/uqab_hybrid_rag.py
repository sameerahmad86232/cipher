"""Python offline/Modal hybrid RAG pipeline for Uqab 1.2:
- BM25 keyword search (diacritic-stripped + redirect alias expansion)
- Optional dense multilingual embedding search (BAAI/bge-m3 or intfloat/multilingual-e5-base)
- Reciprocal Rank Fusion (RRF) + optional cross-encoder reranker (BAAI/bge-reranker-v2-m3)
- Abstention gate ("I don't know") + exact source citations on every card
- Optional --build-embeddings flag exporting rag_embeddings.bin + rag_embeddings_meta.json for uqab-chat/api/_rag.js
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import unicodedata
from collections import Counter, defaultdict
from typing import Any

ABSTENTION_KS = "مےٚ چھُنہٕ یَتھ سوالَس بابت پَکٕ زانٛکٲری موٗجوٗد۔ مِہربٲنی کٔرِتھ سُوال واضِح کٔرِو یا کانٛہہ پَکٕ حَوالہٕ دِیو۔"
ABSTENTION_EN = "I don't have verified information to answer this question accurately. Please clarify or share a reliable source."

TOKEN_RE = re.compile(r"[a-z0-9]{2,}|[\u0600-\u06FF\u0750-\u077F]{2,}", re.IGNORECASE)
STOP = {
    "the", "and", "for", "are", "but", "not", "you", "all", "can", "was", "who", "what",
    "when", "where", "which", "with", "from", "that", "this", "have", "been", "about",
    "منز", "تہ", "اکھ", "کیاہ", "کس", "پٹھ", "خاطر", "چھ", "اوس", "اس",
}


def strip_marks(s: str) -> str:
    n = unicodedata.normalize("NFD", str(s or ""))
    return (
        "".join(c for c in n if not unicodedata.category(c).startswith("M"))
        .replace("\u0640", "")
        .replace("ك", "ک")
        .replace("ڪ", "ک")
        .replace("ي", "ی")
        .replace("ى", "ی")
        .lower()
    )


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN_RE.findall(strip_marks(text)) if t not in STOP]


class UqabHybridRAG:
    def __init__(self, cards_path: str, aliases_path: str | None = None) -> None:
        self.cards: list[dict[str, Any]] = []
        with open(cards_path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    self.cards.append(json.loads(line))
        self.aliases: dict[str, str] = {}
        if aliases_path and os.path.exists(aliases_path):
            self.aliases = json.load(open(aliases_path, encoding="utf-8"))

        # Build BM25 inverted index
        self.inverted: dict[str, list[tuple[int, int]]] = defaultdict(list)
        self.doc_lens: list[int] = []
        for idx, c in enumerate(self.cards):
            t_toks = tokenize(c.get("title", ""))
            b_toks = tokenize(c.get("text", ""))
            self.doc_lens.append(max(1, len(t_toks) + len(b_toks)))
            tf: Counter[str] = Counter()
            for t in t_toks:
                tf[t] += 3
            for t in b_toks:
                tf[t] += 1
            for tok, cnt in tf.items():
                self.inverted[tok].append((idx, cnt))
        self.avg_len = sum(self.doc_lens) / max(1, len(self.doc_lens))
        self._embedder = None
        self._reranker = None
        self._embeddings = None

    def _expand(self, toks: list[str]) -> list[str]:
        out = set(toks)
        for t in toks:
            if t in self.aliases:
                out.update(tokenize(self.aliases[t]))
        return list(out)

    def build_embeddings(self, model_name: str, out_dir: str) -> None:
        """Build L2-normalized float32 embeddings compatible with uqab-chat/api/_rag.js."""
        import numpy as np
        from sentence_transformers import SentenceTransformer

        model = SentenceTransformer(model_name)
        texts = [f"{c.get('title', '')}\n{c.get('text', '')[:600]}" for c in self.cards]
        vecs = model.encode(texts, batch_size=64, normalize_embeddings=True, show_progress_bar=True)
        vecs = np.asarray(vecs, dtype=np.float32)
        os.makedirs(out_dir, exist_ok=True)
        bin_path = os.path.join(out_dir, "rag_embeddings.bin")
        meta_path = os.path.join(out_dir, "rag_embeddings_meta.json")
        vecs.tofile(bin_path)
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump({"model": model_name, "dim": int(vecs.shape[1]), "rows": int(vecs.shape[0])}, f, indent=2)
        print(f"Wrote {bin_path} ({vecs.shape}) and {meta_path}")

    def search(
        self,
        query: str,
        top_k: int = 5,
        min_score: float = 4.2,
        dense_model: str | None = None,
        reranker_model: str | None = None,
    ) -> dict[str, Any]:
        base = list(dict.fromkeys(tokenize(query)))
        if not base:
            return {"abstained": True, "reason": "empty_query", "results": [], "message_ks": ABSTENTION_KS}
        q_toks = self._expand(base)
        base_set = set(base)

        N = len(self.cards) or 1
        scores: dict[int, float] = defaultdict(float)
        for tok in q_toks:
            postings = self.inverted.get(tok)
            if not postings:
                continue
            df = len(postings)
            idf = math.log(1 + (N - df + 0.5) / (df + 0.5))
            w = 1.0 if tok in base_set else 0.65
            for doc_id, tf in postings:
                norm_tf = (tf * 2.2) / (tf + 1.2 * (0.35 + 0.65 * (self.doc_lens[doc_id] / self.avg_len)))
                scores[doc_id] += w * idf * norm_tf

        bm25_top = sorted(scores.items(), key=lambda x: -x[1])[:60]
        rrf: dict[int, float] = {}
        bm25_map: dict[int, float] = {}
        for rank, (doc_id, sc) in enumerate(bm25_top):
            rrf[doc_id] = 1.0 / (60 + rank + 1)
            bm25_map[doc_id] = sc

        if dense_model and self._embeddings is not None:
            import numpy as np
            from sentence_transformers import SentenceTransformer

            if self._embedder is None:
                self._embedder = SentenceTransformer(dense_model)
            qv = self._embedder.encode([query], normalize_embeddings=True)[0]
            sims = self._embeddings @ qv
            top_dense = np.argsort(-sims)[:40]
            for rank, doc_id in enumerate(top_dense):
                d_id = int(doc_id)
                rrf[d_id] = rrf.get(d_id, 0.0) + 1.0 / (60 + rank + 1)

        cands = sorted(rrf.items(), key=lambda x: -x[1])[:30]
        if reranker_model and cands:
            from sentence_transformers import CrossEncoder

            if self._reranker is None:
                self._reranker = CrossEncoder(reranker_model)
            pairs = [(query, f"{self.cards[i].get('title','')}: {self.cards[i].get('text','')[:500]}") for i, _ in cands]
            r_scores = self._reranker.predict(pairs)
            ranked = sorted(
                [(i, float(rs), bm25_map.get(i, 0.0)) for (i, _), rs in zip(cands, r_scores)],
                key=lambda x: -x[1],
            )
        else:
            q_norm = strip_marks(query).strip()
            ranked = []
            for i, r in cands:
                c = self.cards[i]
                t_norm = strip_marks(c.get("title", "")).strip()
                exact_bonus = 18.0 if (len(q_norm) >= 2 and t_norm == q_norm) else (6.0 if (len(q_norm) >= 3 and t_norm.startswith(q_norm)) else 0.0)
                t_mult = 0.78 if c.get("t") == "wiki_fact" else (1.12 if c.get("t") in ("wiki_body", "wiki_lead") else 1.0)
                ranked.append((i, (bm25_map.get(i, 0.0) + r * 180.0 + exact_bonus) * t_mult, bm25_map.get(i, 0.0)))
            ranked.sort(key=lambda x: -x[1])

        kept = []
        for doc_id, final_sc, b_sc in ranked:
            if final_sc < min_score and not reranker_model:
                continue
            c = self.cards[doc_id]
            kept.append({
                "id": c.get("id", ""),
                "title": c.get("title", ""),
                "src": c.get("src", ""),
                "url": c.get("url", ""),
                "license": c.get("license", ""),
                "tier": c.get("tier", ""),
                "score": round(final_sc, 3),
                "bm25": round(b_sc, 3),
                "text": c.get("text", ""),
            })
            if len(kept) >= top_k:
                break

        if not kept:
            return {
                "abstained": True,
                "reason": "no_relevant_card",
                "results": [],
                "message_ks": ABSTENTION_KS,
                "message_en": ABSTENTION_EN,
            }
        return {"abstained": False, "reason": "ok", "results": kept}


def main() -> None:
    ap = argparse.ArgumentParser(description="Uqab 1.2 Hybrid RAG CLI")
    ap.add_argument("--cards", default="data/uqab_11/knowledge_base_v2/cards.jsonl")
    ap.add_argument("--aliases", default="uqab-chat/data/rag_aliases.json")
    ap.add_argument("--query", help="Run a retrieval query")
    ap.add_argument("--top-k", type=int, default=3)
    ap.add_argument("--build-embeddings", metavar="MODEL", help="e.g. BAAI/bge-m3")
    ap.add_argument("--emb-out", default="uqab-chat/data")
    args = ap.parse_args()

    rag = UqabHybridRAG(args.cards, args.aliases)
    if args.build_embeddings:
        rag.build_embeddings(args.build_embeddings, args.emb_out)
        return
    if args.query:
        res = rag.search(args.query, top_k=args.top_k)
        print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
