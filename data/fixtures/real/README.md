# Real fixture set

Prices of real Nasdaq Helsinki stocks and the index for the evaluation
(SPEC.md 7.2, 14). They are the trigger's input only. The agents get their
evidence from web search (`--evidence web`), not from this directory.

```
prices/<TICKER>.csv          header: date,close
```

Source: closing prices downloaded from Nasdaq; the team checked that the
terms allow publishing them in this repository (docs/decisions.md).

The evidence the team found by hand for each event (the release or article
that shows the cause) goes into `data/eval/events.yaml` as `key_evidence`:
title, publish date and URL only, never full texts (SPEC 7.3). It is the
ground truth for the evaluation and is never given to the agents.
