# Kashmiri Indic Wikipedia text subset

`articles.jsonl` contains the Kashmiri (`ks`) rows extracted from Mansi Aggarwal's
*Indic Wikipedia Text Corpus: 20 Languages* Kaggle dataset. The dataset is
licensed CC BY-SA 4.0. The extracted rows retain the original article URL,
page ID, last edit timestamp, title, and categories so attribution and the
underlying Kashmiri Wikipedia source can be traced. The source's dataset card
says the corpus was collected through Wikipedia's public MediaWiki API.

A conservative text filter retained paragraphs with at least five words and at
least 90% Perso-Arabic letters; exact duplicate paragraphs were removed. See
`manifest.json` for row counts and exclusions.

This is monolingual Kashmiri text. It can support terminology, reading, and
language-model fluency work, but it is not English↔Kashmiri parallel data and
must not be inserted into parallel translation pairs. CC BY-SA 4.0 requires
attribution and share-alike terms when redistributing this material or adapted
versions. See `LICENSE.txt`.

**Attribution:** Mansi Aggarwal, *Indic Wikipedia Text Corpus: 20 Languages*,
Kaggle (CC BY-SA 4.0), https://www.kaggle.com/datasets/mansiaggarwal88/indian-language-wikipedia-corpus-20-languages.
Underlying Kashmiri Wikipedia article URLs are included per record.

Rebuild the subset from the Kaggle archive with:

```sh
python scripts/import-kaggle-indic-wikipedia-kashmiri.py path/to/dataset.zip
```
