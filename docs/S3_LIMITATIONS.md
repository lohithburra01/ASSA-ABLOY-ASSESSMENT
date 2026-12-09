# S3 limitations and next steps

## 1. Known limits

| Limit | Effect | Why it is acceptable here |
|---|---|---|
| The run workspace is a folder on the replica's disk, not its own sandbox | AI-written code runs in the same container as the API (with no secrets in its environment, fixed commands and time limits) | the micro-repo holds only public data; tools are narrow and guarded |
| Update during a run | updating the app starts a new revision; its start-up marks every in-progress run FAILED "workspace lost on restart" | don't update while a run is in progress |
| Review right after the run | with 0 replicas when idle, an unreviewed run's workspace goes when the replica stops | the CLI asks for review straight after the run |
| No resume after a restart | in-progress runs become FAILED | the PDF asks S3 for no resume |
| At most 1 replica | one run's state lives in one replica's memory and disk | enough for one engineer's weekly request |
| Checks prove "nothing broke", not "the request is done" | in live use the engineer's review (diff + frame) is the guard; in evals the hidden tests check the request's contract | review before commit is required |
| One run per eval case | a pass can flip between runs | results and every verdict are published per case |
| No output-token limit per AI call | OpenRouter reserves the maximum per call in flight; parallel runs can be refused for credit | runs are sequential in normal use |
| Only the renderer slice of the F1 repo | options whose modules stay in the F1 repo are listed as "not available here" | the micro-repo holds what a renderer change needs |
| No network | live OpenF1 data cannot be fetched; such requests escalate | cached laps cover the four tracks |

## 2. Next steps

1. **Sandbox per run:** Azure Container Apps dynamic sessions (a Hyper-V sandbox per run, built for "AI agents
   and user-provided code"). The workspace moves there; the tool layer stays the same.
2. **Durable workspace:** keep each run's copy in storage so an update or idle stop does not lose it, and runs
   can be reviewed later.
3. **Output-token limit per call** to cut the credit reserved per call and allow parallel runs.
4. **More runs per case (pass^k)** and a human check of the grader's answers, reported as true-positive and
   true-negative rates.
5. **Apply an accepted change to the real F1 repo** as a pull request the engineer merges, instead of a branch
   in the run's copy.
