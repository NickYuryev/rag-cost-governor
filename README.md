# Filing check

Checks the numbers in a draft about a US company against what that company filed with the SEC.

AI now writes a lot of first drafts of financial text. Someone still has to check every number before signing them
off, which is slow, and the errors are hard to see: the number is often real, but belongs to another year, segment or
share count. This tool reads a draft, looks up the figures, and says what is wrong and where the right number is in the
filing.

| Draft says | Verdict |
|---|---|
| NVIDIA's split-adjusted diluted EPS was $11.93 in fiscal 2024 | **Wrong.** That is the figure from before the share split. The latest filing shows $1.19. |
| Azure alone brought in $214.4 billion | **Wrong.** No revenue is reported for Azure. $214.4 billion is Microsoft Cloud. |
| Microsoft's capital expenditure reached $115.9 billion in fiscal 2025 | **Wrong year.** That is fiscal 2026. Fiscal 2025 was $64.55 billion. |

## How it works

The model only reads. Code decides every verdict, using the figures each company tagged in its own filings.

```mermaid
flowchart TB
    subgraph setup["Once, before any check"]
        direction LR
        sec["SEC EDGAR<br/>60 annual reports, 20 companies"] --> parse["Read the XBRL tags<br/>company, measure, segment, period, value"]
        parse --> facts[("SQLite<br/>74,849 tagged facts")]
    end

    subgraph check["Each check"]
        direction TB
        draft["Your draft"] --> reader["Reader: Claude Haiku 5.5<br/>lists each figure, judges nothing"]
        reader --> guard{"Is it in the draft,<br/>word for word?"}
        guard -- yes --> lookup["Lookup, plain code<br/>finds the tagged fact and compares"]
        lookup --> verdict["Confirmed, wrong, out of date,<br/>needs detail or can't confirm,<br/>with a reason and a link to the filing"]
        guard -- no --> cant["Can't confirm"]
        draft -. "figures the reader missed" .-> missed["Not checked"]
    end

    facts --> lookup
```

1. A small model (Claude Haiku 5.5) reads the draft and lists the claims. It does not judge them.
2. Code checks that each claim is in the draft word for word, then looks the figure up in the tags companies add to their own filings.
3. Code gives the verdict: confirmed, wrong, out of date, needs detail, or can't confirm. The same claim always gets the same answer.

If it can't match a figure it says so. Figures that no claim covers are listed as not checked.

## Results

**Drafts written by AI.** Claude Haiku wrote summaries of 20 companies from memory. I settled each figure by hand.

| | Figures | Wrong in the draft | Wrong and flagged | Wrong but confirmed | Correct but flagged wrong |
|---|---|---|---|---|---|
| First batch, 8 companies, used to fix the rules | 116 | 17 | 17 | **0** | 0 |
| Second batch, 12 companies, rules frozen before it was written | 158 | 63 | 62 | **0** | 3 of 94 |

The 63rd was marked "can't confirm". The three false alarms, two of them caused by Meta counting finance leases in its
capital expenditure, have since been fixed. The other figures in the first batch were 88 correct, 2 since restated and
9 that can't be looked up.

The table above used claims listed by hand-run model calls. Run end to end, with the tool's own reading step:

| | Claims listed | Wrong and flagged | Wrong but confirmed | Correct but flagged wrong | Correct and confirmed | Cost |
|---|---|---|---|---|---|---|
| First batch | 112 | 17 of 17 | **0** | 0 | 84 of 88 | $0.004 |
| Second batch | 158 | 61 of 63 | **0** | 0 | 90 of 94 | $0.006 |

The reading step missed four figures in the first batch. All four were listed as not checked, so none passed silently.
Correct figures that weren't confirmed were marked "needs detail" or "can't confirm", not wrong.

**Against plain Haiku.** The same model, given the claims, the filings and a search tool, and asked for a verdict on each:

| | Wrong but confirmed | Out of date but confirmed | Unsupported but confirmed | Correct but flagged wrong | Cost, both batches |
|---|---|---|---|---|---|
| This tool | 0 | 0 | 0 | 0 | $0.01 |
| Haiku with search | 1 | 1 | 4 | 3 | $0.11 |

Haiku did well: it flagged 77 of 80 wrong figures. But it confirmed six figures it shouldn't have and
cost about ten times as much. Its verdicts also come without a link to the line in the filing.

**A cheaper reader.** The model only lists the figures, so could a cheaper one do it? Both batches, 80 wrong and
182 correct figures:

| Reading model | $ per 1M tokens in / out | Wrong and flagged | Correct and confirmed | Wrong but confirmed | Cost, both batches |
|---|---|---|---|---|---|
| Claude Haiku 5.5 | 0.10 / 0.50 | 78 | 176 | 0 | $0.010 |
| Qwen 3.7 Flash | 0.03 / 0.13 | 43 | 129 | 0 | $0.003 |
| Mistral Nemo | 0.03 / 0.03 | 46 | 80 | 0 | $0.001 |
| Amazon Nova Micro | 0.035 / 0.14 | 28 | 19 | 0 | $0.002 |
| Amazon Nova Lite | 0.06 / 0.24 | 2 | 25 | 0 | $0.004 |

None of them got a wrong figure confirmed: the code still checks every claim against the draft and the filing. A weaker
reader makes the tool miss more, and the misses show as "can't confirm" or "not checked". Haiku costs half a cent a draft,
so the saving isn't worth it. Two more cheap models (gpt-oss-120b, Gemini 3.5 Flash Lite) can't turn their hidden reasoning
off, and Gemma 3 12B didn't answer in time. Qwen named Walmart's "U.S." segment without the company name, which showed a
gap in the segment matching. That is fixed.

**Planted mistakes.** About 9,350 true statements altered by code (wrong year, unit, segment, metric, made-up number,
figure since restated): none confirmed. Of 2,814 true statements, 2,787 were confirmed and 27 were marked "needs detail"
because the filing has two figures under the same name. This tests the rules only. The mistakes come from the same data
the rules look at, and the model's reading step is not part of it.

## Why this is not a search tool

The project began as a comparison of ways to search filings (RAG). 60 filings, 16,130 passages, and 33 questions whose
answer is printed in a filing. Does the search return a passage with the right figure, from a right filing?

| Search | First result | Top 8 | Top 20 | Top 8 results from a right filing |
|---|---|---|---|---|
| Keyword (BM25) | 14 | 23 | 25 | 49% |
| Meaning (bge-small embeddings) | 9 | 25 | 29 | 63% |
| Both, merged | 16 | 25 | 30 | 59% |

- With 33 questions, a gap of two is noise. No method is clearly best at eight results.
- Between 37% and 51% of the top eight came from a filing that doesn't hold the answer: another company, or another year's report that looks much the same.
- Questions that compare companies mostly failed: at best 2 of 5 in the top eight. One search can't cover several companies.
- A passage counts if it contains the right number, so a few matches may be luck.

So search can leave a model holding last year's number, which is the error this tool exists to catch. For figures,
looking up the tag is the better tool. Search still suits questions about the text.

**Full answers.** The same 40 questions answered by Haiku 5.5, with passages from each search, as a tool loop, or with
a lookup of the tagged figures. Graded by code against the SEC figure.

| Method | Right | Lookup | Year | Segment | Restated | Compare | Growth | Not reported | Text | $ per 1,000 answers | Seconds |
|---|---|---|---|---|---|---|---|---|---|---|---|
| From memory | 10/40 | 0/8 | 4/6 | 0/5 | 2/4 | 0/5 | 0/4 | 3/3 | 1/5 | 0.23 | 2.1 |
| Keyword | 27/40 | 8/8 | 4/6 | 3/5 | 2/4 | 2/5 | 0/4 | 3/3 | 5/5 | 0.68 | 1.6 |
| Meaning | 30/40 | 8/8 | 6/6 | 4/5 | 3/4 | 0/5 | 1/4 | 3/3 | 5/5 | 0.71 | 1.4 |
| Both, merged | 30/40 | 8/8 | 4/6 | 5/5 | 3/4 | 1/5 | 1/4 | 3/3 | 5/5 | 0.72 | 1.5 |
| Model searches for itself | 37/40 | 8/8 | 6/6 | 5/5 | 3/4 | 5/5 | 3/4 | 2/3 | 5/5 | 3.37 | 3.4 |
| Tagged-figure lookup | 38/40 | 7/8 | 6/6 | 4/5 | 4/4 | 5/5 | 4/4 | 3/3 | 5/5 | 1.56 | 2.9 |

- Searching once and answering gets the plain lookups right but fails comparisons and growth rates, which need figures from several filings.
- Letting the model search for itself fixes that, at about five times the cost.
- Looking up the tagged figures does as well for half the cost of that, and its answers point at the exact fact.
- Reruns moved single methods by one or two questions, so treat gaps that small as noise.

## Limits

- 20 large US companies, three 10-Ks each, full-year figures, 14 measures. No quarters, margins, forecasts or adjusted figures.
- It can't check statements without numbers.
- The model can miss a claim or misread which company or measure a number belongs to. Percentages and dollar amounts it misses are listed; other numbers, such as head counts, are not.
- The hand check was made against the filings' printed tables, but with the tool's verdicts in view and not by an outside reviewer.

## Run it

Needs Python 3.12.

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/filings build --no-vectors   # downloads 60 filings, about 170 MB
.venv/bin/filings app                  # opens the page in your browser on a free port
.venv/bin/filings web                  # or on http://localhost:4100
```

The example on the page works without a key. For your own drafts, copy `.env.example` to `.env` and add an OpenRouter key.
Spending stops at `FILINGS_MAX_USD` (default $4).

`filings check draft.txt` does the same in a terminal and exits with an error if a figure is wrong or out of date.

To repeat the measurements:

```bash
.venv/bin/filings build                # with embeddings: 30 to 60 minutes on a laptop
.venv/bin/python eval/planted.py
.venv/bin/python eval/drafts.py
.venv/bin/python eval/run.py search
.venv/bin/python eval/run.py answers   # needs a key
.venv/bin/python eval/judge.py         # needs a key
FILINGS_MODEL=qwen/qwen3.7-flash .venv/bin/python eval/readers.py   # needs a key
```

[How this would run on AWS](docs/aws-design.md)
