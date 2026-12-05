# Kashmiri textbook references and review fixtures

This folder is an evaluation/reference set, not a training corpus. The OCR
used an Urdu-script recognition model and must not be treated as ground truth.
It had trouble with Kashmiri vowel marks, nested letter shapes, and illustrated
layouts. Source page numbers below are PDF page numbers unless marked as printed.
The source PDFs, book artwork, long passages and raw OCR are not redistributed.

| Reference | Extent | Findings and suggested use |
|---|---:|---|
| JKBOSE Kashmiri alphabet primer, 2006 | 52 pages | Illustrated introductory words on pp. 9–49; alphabet grid on p. 50; picture naming on p. 51; numbers 1–10 on p. 52. Useful for spelling and vocabulary recall. |
| JKBOSE counting chart | 2 pages (printed 35–36) | Number words for 1–100. Useful for checking translation quantities and TTS number reading. |
| JKBOSE illustrated sound-and-symbol guide | 25 pages | Short reading examples and drills; sound/sign charts on pp. 24–25. Useful for a speaker-checked pronunciation list. The later re-upload was byte-identical and is not a second source. |
| JKBOSE Class 3 Kashmiri textbook front matter, 2008 | 8 pages | Contents on pp. 3–4, sound/sign examples on pp. 7–8. The supplied fragment ends before lesson 1. |
| JKBOSE Class 3 Kashmiri, spring lesson | 4 pages (printed 18–21) | Short original-language reading about seasons and Srinagar's gardens, with picture sentences, comprehension questions, word forms, and a word-building grid. Useful for seasonal vocabulary and held-out checks. English glosses in this folder were added for review; they are not publisher-supplied translations. |

## How to use

- Check every candidate against the relevant page or a native speaker before promotion.
- For translation, measure whether the number or named place survives. Do not
  require exact string equality on unresolved vowel marks.
- For TTS, record a native speaker reading the approved forms and evaluate
  naturally occurring minimal contrasts. A printed chart provides no audio.
- Put OCR and unreviewed machine output on separate tracks from owner-approved
  sentence pairs. The separate everyday-sentence collection and corrections are
  not part of this public reference commit.
