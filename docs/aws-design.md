# Running the checker on AWS

Design only. Nothing here is deployed. The working version runs on a laptop.

## Who it is for and what it must do

A finance team that uses AI to draft reports, where a named person signs off the numbers.

| Need | Target |
|---|---|
| Never confirm a wrong figure | A figure that cannot be matched is "can't confirm", never "confirmed" |
| Drafts may hold unpublished results | No draft is kept for longer than the team chooses, and none is used to train a model |
| A reviewer can be asked later why a figure passed | Every verdict keeps the filing, the tagged value and the code version |
| A new 10-K is usable the day it is filed | Filings are picked up within the hour |
| Use is bursty, with peaks at results season | No servers running while idle |

Assumed size for the sums below: 50 reviewers, 2,000 drafts a month, 500 companies.

## The design

```mermaid
flowchart LR
  user([Reviewer]) --> cf[CloudFront + WAF]
  cf --> s3w[(S3: web page)]
  cf --> api[API Gateway HTTP API<br/>Cognito sign-in]
  api --> submit[Lambda: submit]
  submit --> jobs[(DynamoDB: checks)]
  submit --> q[[SQS]]
  q --> check[Lambda: check]
  check --> br[Bedrock: Claude Haiku<br/>finds the claims]
  check --> facts[(DynamoDB: facts)]
  check --> jobs
  q -.-> dlq[[Dead-letter queue]]

  eb[EventBridge Scheduler<br/>hourly] --> poll[Lambda: look for new 10-Ks]
  sec([SEC EDGAR]) --> poll
  poll --> q2[[SQS]]
  q2 --> parse[Lambda: parse tags]
  parse --> raw[(S3: original filings)]
  parse --> facts
```

**Checking a draft.** The page sends the draft and gets an id back at once. A worker asks the model for
the claims, looks up each one, and saves the verdicts. The page asks for the result every second.

**Loading filings.** Once an hour a function asks the SEC for new 10-Ks and queues them. Another function
reads the tagged figures out of each filing. The original is kept, so any verdict can be traced to the
file it came from.

## Decisions

| Decision | Why | What I turned down |
|---|---|---|
| **No vector database** | Each check is an exact lookup: company, metric, period. Similar is not good enough, because last year's figure looks almost identical to this year's. | Bedrock Knowledge Bases. A good fit for questions about the text of filings, and what I would add for checking statements that are not numbers. |
| **DynamoDB for facts** | One known query. Key: `ticker#metric`, sorted by `period#segment#filed`. One request returns every year and restatement the rules need. | Aurora. Worth it once analysts want to ask their own questions across companies. |
| **A queue, not a direct call** | API Gateway's HTTP API stops waiting after 30 seconds and that limit can't be raised. A long draft can take longer. | Response streaming, which needs a REST API. Simpler for the page, but the work is lost if the browser closes. |
| **The model only reads** | Code decides every verdict. The same draft and filings give the same verdict, and a reviewer can read the rule. | Asking the model to judge. It can agree with a wrong number. |
| **Lambda** | Work arrives in bursts and each check is mostly waiting on the model. | Fargate. Cheaper only with steady load all day. |
| **Facts from tagged filings** | Companies tag these figures themselves as part of filing. | Reading numbers out of tables with a model, which adds errors to the source we check against. |

## Security

- **Drafts:** encrypted with a customer-managed KMS key. DynamoDB deletes them on a timer (default 7 days;
  deletion can lag the timer, so reads also check the expiry).
- **The model:** Bedrock's data retention mode set to `none` for the account and Region. Model invocation logging stays off,
  because it would copy drafts into a log. The EU inference profile is used from London, so a draft is processed
  in London or an EU Region. A client that needs UK-only processing needs a different model option; check this first.
- **Draft text is untrusted:** it could contain instructions to the model. The model has no tools and cannot
  set a verdict, so the worst it can do is miss or misread a claim. Every claim must appear word for word in the
  draft, and numbers with no claim are listed as not checked.
- **Access:** each function has its own role. Only the parser can write facts; the checker can only read them.
- **Between teams:** the team id comes from the sign-in token, never from the request, and starts every key.

## When things go wrong

| Failure | What happens |
|---|---|
| Bedrock is slow or throttles | The job stays queued and is retried. After 5 tries it goes to the dead-letter queue, an alarm fires, and the page says the check failed. It never shows an empty "no errors" result. |
| The model returns something unusable | The check fails with an error. It is not treated as a draft with no claims. |
| The SEC site is down | Checks continue on the filings already loaded. The page shows the latest filing date for each company. |
| A filing parses badly | It goes to a dead-letter queue. The earlier filing stays in use until it is fixed. |
| The same message arrives twice | Writes use fixed ids, so the second one changes nothing. |
| Someone sends thousands of drafts | Per-user limits at the API. The queue's maximum concurrency caps how fast money can be spent on the model. |
| A Region is lost | Facts can be rebuilt from the SEC. Accounts and recent checks restore from DynamoDB point-in-time backups. There is no second live Region: a few hours' delay is acceptable for this work. |

Alarms: messages in either dead-letter queue, oldest message over 2 minutes, share of claims that are
"can't confirm" rising (an early sign that a company changed its tags), no new filing in 7 days, monthly spend.

## Cost

Estimates, not a quote. At 2,000 drafts a month with about 15 figures each:

| Item | Working | Per month |
|---|---|---|
| Model | about 1,000 tokens in and 1,200 out per draft, at $0.10 and $0.50 per million (OpenRouter's Claude Haiku 5.5 rate; check Bedrock's price for London) | about $1.50 |
| DynamoDB | under 100 reads per draft at $0.125 per million (US East) | under $1 |
| Lambda, SQS, API Gateway, S3 | a few thousand short requests | a few dollars at most |
| Customer-managed KMS key, WAF, alarms | fixed charges, and the largest part of the bill | price in the calculator first |

The useful point for a customer: running cost is not what decides this. The time reviewers spend checking by hand is.

For comparison, a Bedrock Managed Knowledge Base is $5 per GB a month plus $1 per 1,000 searches
([AWS](https://aws.amazon.com/blogs/machine-learning/migrate-to-amazon-bedrock-managed-knowledge-base-with-your-coding-agent/)).
That is also cheap. It is left out because it finds similar text, and this job needs the exact figure.

## If it grew

1. **Ten times the drafts:** raise the queue's concurrency and the Bedrock quota. Nothing else changes.
2. **Statements without numbers** ("the company expects to open 40 stores"): add a Bedrock Managed Knowledge Base
   over the filings and show the passage next to the claim. The person decides, not the system.
3. **A client's own figures:** a table per client, loaded from their finance system, with the same rules.
4. **Quarterly reports:** the same parser on 10-Qs. The rules need a quarter field and year-to-date handling.

## Build order

1. Facts table and the hourly loader, checked against the laptop version's test set.
2. Check worker behind the API, for one team.
3. Sign-in, limits, alarms and the deletion timer. Only then real drafts.

All of it defined in CDK, with the planted-error test run in the pipeline: a single false "confirmed" stops the release.
