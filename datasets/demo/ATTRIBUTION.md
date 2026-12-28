# Realistic demo specimens — source and license

The six `fantasyid_*.jpg` files in this folder (and the copies in `frontend/demo/`) come from **FantasyID**, a public research dataset of realistic synthetic ID cards:

- Dataset: FantasyID — *FantasyID: A dataset for detecting digital manipulations of ID-documents* (Korshunov, Mohammadi, Vidit, Ecabert, Marcel; IJCB 2025)
- Official record: https://zenodo.org/records/17063366 (DOI 10.34777/c966-nn94)
- License: Creative Commons Attribution 4.0 International (CC BY 4.0), with some samples under CC0
- Project page: https://www.idiap.ch/en/dataset/fantasyid
- Images used here were retrieved from the Hugging Face mirror `34data/FantasyID-real` (row offsets 5 and 60) and `34data/FantasyID-fake` (row offsets 150 and 60), filenames `0014.jpg`, `0061.jpg`, `0152.jpg`, `0061.jpg`.

The cards are fantasy designs that resemble official identity cards. Personal details are fictional and were generated for the dataset. The portraits are real faces taken by the dataset authors from public face datasets with open or research-compatible terms, printed on synthetic cards. Do not treat any of these images as a real person's identity document.

## Files

| Repository file | FantasyID sample | Purpose |
|---|---|---|
| `fantasyid_genuine_01.jpg` | Real, row offset 5 (`0014.jpg`) | Bona fide synthetic card with realistic portrait |
| `fantasyid_genuine_02.jpg` | Real, row offset 60 (`0061.jpg`) | Second bona fide synthetic card |
| `fantasyid_face_swapped_01.jpg` | Fake, row offset 150 (`0152.jpg`) | Manipulated card with a swapped portrait |
| `fantasyid_text_altered_01.jpg` | Fake, row offset 60 (`0061.jpg`) | Manipulated card with altered text fields |
| `fantasyid_reference_match_01.jpg` | Derived from genuine_01 | Reference portrait cropped from the same synthetic card |
| `fantasyid_reference_other_01.jpg` | Derived from genuine_02 | Reference portrait cropped from a different synthetic card |

## Changes made for this repository

- The four card images were resized to 1600 px wide and saved as JPEG quality 88 to keep the repository small.
- The two reference portraits were cropped around the largest detected portrait on the original high-resolution cards and resized to a maximum side of 640 px.

The older `demo_*.png` and `selfie_*.jpg` files remain as legacy fixtures for existing tests. They are no longer listed in the workbench demo scenarios.
