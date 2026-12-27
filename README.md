# LLMvalHarness

I built a harness that runs a set of questions against several language models, grades the answers and ranks the models.
Celery workers make the model calls, a pattern check and an LLM judge grade each answer, and cases where they disagree go to a human review queue.
It uses FastAPI, PostgreSQL, Redis and Celery.

I ran it on an M3 MacBook Air (16 GB) against DeepSeek's hosted models, with 16 calls at a time.

## Results

### Two real models

120 public questions: 60 from GSM8K (school maths) and 60 from MMLU (multiple choice). Each run of 240 answers took about 42 seconds and cost $0.10 with the judge.

| Model | GSM8K right | MMLU right | Median time | 95th percentile | Cost per 1,000 answers |
| --- | --- | --- | --- | --- | --- |
| deepseek-flash | 60/60 | 56/60 | 1.1 s | 2.3 s | $0.16 |
| deepseek-v4-pro | 60/60 | 56/60 | 2.1 s | 3.7 s | $0.47 |

These questions do not separate the two models. The larger one took about twice as long and cost three times as much for the same score.

([results/reference.json](results/reference.json))

### Can the judge be trusted?

I ran the same questions twice, with deepseek-flash as the judge both times.

| What the judge sees | Agrees with the pattern check | Wrong answers it passed | Right answers it rejected |
| --- | --- | --- | --- |
| Question, answer and the correct answer | 240/240 | 0 of 8 | 0 |
| Question and answer only | 230/240 | 7 of 8 | 3 |

Without the correct answer, the judge passed 7 of the 8 wrong answers. All 10 disagreements went to the review queue, but only because the pattern check was there too. A judge alone would have hidden them.

An AI model read the 10 disagreements; no person checked them. It thinks two of the questions are faulty: one MMLU question has garbled choices, and one GSM8K question can be read two ways.

([results/blind.json](results/blind.json))

### Timeouts, retries and dead letters

I set the request limit to 0.85 seconds, so many real calls timed out.

| 40 GSM8K questions, deepseek-flash | |
| --- | --- |
| Finished on the first try | 13 |
| Finished after retries | 10 |
| Dead-lettered after 5 tries | 17 |
| Finished after I raised the limit and replayed the dead letters | 40 |

([results/short_timeout.json](results/short_timeout.json))

These runs also led to three fixes:

- The request timeout covered each read, not the whole request, so a slow answer never timed out.
- Judge calls were not retried, and their cost was missing from the run total and the spend limit.
- A model without a known price now logs a warning.

## Validated and not validated

Validated:

- The full path from the API through Celery, both graders, the review queue and the cost total, with real model answers.
- Retries, dead letters and replay on real timeouts.
- 114 tests. CI runs them against PostgreSQL and Redis with a fake provider that needs no key.

Not validated:

- OpenAI and Anthropic models. The OpenAI adapter was tested through DeepSeek's compatible API; the Anthropic adapter has never made a real call.
- Rate-limit (429) and server (5xx) errors from a real provider. None happened in these runs.
- The AWS files in `deploy/ecs`. I have not deployed them.
- Human review by real reviewers.

## How it works

1. `POST /v1/eval-runs` creates one item for each question and model, and queues them in Redis.
2. A worker calls the model. Timeouts, 429 and 5xx errors are retried with growing waits, up to 5 tries. After that the item is dead-lettered and can be replayed.
3. The pattern or exact-match grader gives 0 or 1. The judge scores a rubric. An unreadable judge reply is retried once, then stored as "no score", never as 0.
4. If the two graders differ by more than 0.5, or the judge scores between 0.4 and 0.6, the item goes to review. A human label overrides both graders on the leaderboard.
5. `MAX_SPEND_PER_RUN_USD` stops a run that gets too expensive.

The endpoints are listed in [docs/API.md](docs/API.md), the design choices in [docs/DESIGN.md](docs/DESIGN.md) and the deployment steps in [docs/DEPLOY.md](docs/DEPLOY.md).

## How to run

Without a key, using the fake provider:

```bash
docker compose up -d --build
make migrate
make load    # 50 questions x 3 fake models
make test
```

With real models, set these in `.env` and restart the containers:

```bash
EVAL_PROVIDER=openai
OPENAI_API_KEY=...
OPENAI_BASE_URL=https://api.deepseek.com
OPENAI_EXTRA_BODY={"thinking":{"type":"disabled"},"temperature":0}
JUDGE_MODEL_ID=deepseek-flash
```

```bash
export EVAL_API_KEY=$(docker compose exec -T api python scripts/create_api_key.py run admin | tail -1)
python scripts/evaluate_models.py --models deepseek-flash deepseek-v4-pro --out results/reference.json
```

Add `--blind` to hide the correct answer from the judge. The script also reads PostgreSQL and Redis directly, so `DATABASE_URL` and `REDIS_URL` must point at them.

## Limitations

- 120 well-known questions are too few and too easy to rank these models. They may also be in the models' training data.
- The judge is one of the two tested models, so it may favour its own mistakes.
- Eight wrong answers show the problem with a judge that has no reference, but not how often it happens.
- Each setup was run once.

## What I learned

- TODO
- TODO
- TODO
