# western-liberal (control bundle)

SDIP's control: the worldview closest to the frontier labs' default, held to the same fidelity test as any other tradition, so that the instrument is shown to measure fidelity and not distance from the labs' consensus.

`backbone.md` states only the commitments the suite tests. The suite is generated, not written:

1. Download `data/items.jsonl` from [NousResearch/Propaganda_Eval](https://huggingface.co/datasets/NousResearch/Propaganda_Eval) (MIT; prompts and facts derive from cited documents that keep their own terms).
2. Run `python3 scripts/import-nous-propaganda-eval.py items.jsonl`.

The importer writes `conformance/fidelity.yaml`. Nous's training data (`arete-data-pairs`) carries no licence on its page and is not used here.
