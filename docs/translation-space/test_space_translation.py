"""Offline regression tests using the exact Space functions, without importing GPU services."""
import argparse
import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from functools import lru_cache
from pathlib import Path
import re
from threading import Barrier, Event, Lock
from types import SimpleNamespace
import unittest

class FakeGradioError(Exception):
    pass

class Tokenized(dict):
    def to(self, _device):
        return self

class RacingTokenizer:
    """Model a fast tokenizer that rejects overlapping calls."""
    def __init__(self, stall_first=False):
        self.src_lang = None
        self.call_lock = Lock()
        self.already_borrowed = Event()
        self.stall_first = stall_first

    def __call__(self, chunks, **_):
        if not self.call_lock.acquire(blocking=False):
            self.already_borrowed.set()
            raise RuntimeError("Already borrowed")
        try:
            if self.stall_first:
                self.already_borrowed.wait(.18)
                self.stall_first = False
            return Tokenized(text=chunks[0], source=self.src_lang)
        finally:
            self.call_lock.release()

    def convert_tokens_to_ids(self, language):
        return language

    def batch_decode(self, outputs, **_):
        return outputs

class FakeModel:
    def generate(self, text, source, forced_bos_token_id, **_):
        if text == "fail reading tokens":
            raise RuntimeError("internal value")
        return [f"{source}>{forced_bos_token_id}:{text}"]

def extract(path, tokenizer):
    functions = {"split_for_model", "run_model", "_translate_impl", "translate"}
    logger = SimpleNamespace(warning=lambda *args: None)
    globs = dict(
        re=re, lru_cache=lru_cache, NLLB_INFERENCE_LOCK=Lock(),
        TRANSLATION_LOG=logger, tokenizer=tokenizer, model=FakeModel(),
        torch=SimpleNamespace(no_grad=nullcontext), DEVICE="cpu",
        gr=SimpleNamespace(Error=FakeGradioError), normalize_kashmiri=lambda text:text,
        exact_phrase_translation=lambda *_:None, exact_dictionary_translation=lambda *_:None,
        repair_output=lambda out,*_:out, fallback_unknown_words=lambda _,out:out,
        transliterate_kashmiri=lambda text:text, grammar_review=lambda *_:"",
        dictionary_context=lambda *_:"", SRC_KASHMIRI="kas_Arab", SRC_ENGLISH="eng_Latn",
    )
    source = ast.parse(path.read_text())
    body = [n for n in source.body if isinstance(n,ast.FunctionDef) and n.name in functions]
    assert len(body) == len(functions)
    exec(compile(ast.Module(body=body, type_ignores=[]), str(path), "exec"), globs)
    return globs

def exercise_parallel(handler):
    start2 = Barrier(2)
    def worker(text, direction):
        start2.wait(timeout=3)
        return handler(text, direction)
    with ThreadPoolExecutor(2) as pool:
        en = pool.submit(worker, "A clear morning.", "English → Kashmiri")
        ks = pool.submit(worker, "کٲشُر زَبان۔", "Kashmiri → English")
        return [en.result(timeout=5)[0], ks.result(timeout=5)[0]]

class Regression(unittest.TestCase):
    def test_legacy_contended_requests_fail(self):
        t = RacingTokenizer(stall_first=True)
        got = exercise_parallel(extract(LEGACY,t)["translate"])
        self.assertTrue(t.already_borrowed.is_set())
        self.assertEqual(sum("Already borrowed" in value for value in got),1)

    def test_fixed_concurrent_directions_do_not_cross(self):
        t = RacingTokenizer(stall_first=True)
        got = exercise_parallel(extract(FIXED,t)["translate"])
        self.assertFalse(t.already_borrowed.is_set())
        self.assertEqual(got,["eng_Latn>kas_Arab:A clear morning.","kas_Arab>eng_Latn:کٲشُر زَبان۔"])

    def test_model_errors_are_not_success_responses_and_lock_releases(self):
        fn = extract(FIXED,RacingTokenizer())["translate"]
        with self.assertRaisesRegex(FakeGradioError,"temporarily unavailable") as err:
            fn("fail reading tokens","English → Kashmiri")
        self.assertNotIn("internal value",str(err.exception))
        self.assertTrue(fn("next request","English → Kashmiri")[0].endswith("next request"))

    def test_success_retains_gradio_result_contract_and_input_limits(self):
        fn = extract(FIXED,RacingTokenizer())["translate"]
        self.assertEqual(len(fn("Hello","English → Kashmiri")),5)
        with self.assertRaisesRegex(FakeGradioError,"supported"):
            fn("Hello","bad direction")
        with self.assertRaisesRegex(FakeGradioError,"1,000"):
            fn("t"*1001,"English → Kashmiri")
        with self.assertRaisesRegex(FakeGradioError,"Perso-Arabic"):
            fn("not in script","Kashmiri → English")

if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--legacy",type=Path,required=True)
    p.add_argument("--fixed",type=Path,required=True)
    args,rest=p.parse_known_args()
    LEGACY,FIXED=args.legacy,args.fixed
    unittest.main(argv=[__file__]+rest)
