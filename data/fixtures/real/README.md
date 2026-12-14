# Real fixture set

Real historical data collected by the team goes here, in the same layout as
`../synthetic/` (see SPEC.md section 7.2):

```
prices/<TICKER>.csv          header: date,close
news/<TICKER>.json           list of NewsItem
financials/<TICKER>.json     list of QuarterFigures
events/<TICKER>.json         list of CorporateEvent
```

Copyright rule (SPEC 7.3): never store full article or release texts. Store
title, date, source, URL and optionally a short summary (max 300 characters)
written by the team in their own words.

This directory is empty until decisions D1 (market and source) and D2
(evaluation events) are made.
