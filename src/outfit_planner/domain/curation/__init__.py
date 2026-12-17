"""Outfit curation: candidate generation, hard rules, scoring, taste and selection.

The pipeline (see ``curator.build_shortlist`` and ``selection.select_diverse``):

1. generate every structurally valid outfit from the wardrobe;
2. check each against the hard rules (warmth, rain, dress code) and record violations;
3. score each on weather, occasion, colour harmony, taste and variety;
4. keep a varied shortlist, rule-abiding outfits first;
5. (application) let a ranker reorder the shortlist;
6. pick the final outfits, rule-abiding first and sharing few items with each other.
"""
