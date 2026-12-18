# Validator guide

How to set up and run a Pecunia validator. What it evaluates and how it pays is defined in [weekly.md](weekly.md), [submission-contract.md](submission-contract.md) and [scoring-specification.md](scoring-specification.md).

This guide describes contract-v1.3 (`contract.json`), the weekly competition of [weekly.md](weekly.md). The earlier contract-v1.1 (`--contract contract-v1.1.json`) is described in [submission-contract.md](submission-contract.md) §5 and §6.

## 1. Requirements

| Item | Need |
| --- | --- |
| Machine | Linux with an NVIDIA GPU of compute capability 8.0 or newer (bf16). 40 GB or more is recommended; 24 GB is tight |
| Python | 3.12 (the lock is resolved for it); 3.11 or newer without the lock |
| Chain | A hotkey registered on the subnet with a validator permit. On mainnet the stake threshold applies (about 1,000 alpha-equivalent) |
| Chain node | Your own subtensor node is recommended: public endpoints allow about one request per second per IP. Under contract-v1.3 it is required, and it must be an archive node, which keeps the state of past blocks: the validator reads the events of every block, from the start of the week on a first start (section 5), far more requests than a public endpoint allows |
| Hugging Face | Nothing: adapters are public, and the validator reads them anonymously over plain HTTP, never sending a token found on the machine. It reads from `HF_ENDPOINT` if that is set, so leave it unset unless it points at a mirror you trust |
| Hidden benchmark | Access to the hidden pool and its exam file, from the subnet owner |
| Scoring files | The subnet owner's scoring files, next to this repo or where `PECUNIA_DATASETS` points |

## 2. Install

```bash
git clone <pecunia-subnet>
cd pecunia-subnet
pip install --require-hashes -r requirements/validator.lock   # every dependency pinned, by hash
pip install --no-deps -e .
vllm download-kernels                 # precompiled kernels; without them vLLM compiles them at startup
hf download Qwen/Qwen3-VL-8B-Instruct --revision 0c351dd01ed87e9c1b53cbc748cba10e6187ff3b \
    --local-dir /models/Qwen3-VL-8B-Instruct
```

The revision is `base_revision` in `contract.json`. Download exactly that commit, with `--local-dir`. At start-up the validator hashes every file of the folder the engine may load and compares it with the file list Hugging Face gives for that revision: a changed, missing or extra file (an edited chat template, say) and it refuses to start. The hashes are remembered in `<state-dir>/model-files.json`, so a restart re-hashes only files that changed, and needs no network if none did.

`requirements/validator.lock` pins every package the validator installs, with its hashes, so a hijacked release of one of them cannot reach the machine that holds the hotkey. It is resolved for Linux x86-64 and Python 3.12. After changing `pyproject.toml`, regenerate it from `requirements/`: `uv pip compile ../pyproject.toml --extra validator --generate-hashes --python-version 3.12 --python-platform x86_64-manylinux_2_28 -o validator.lock` (and `miner.lock` with `--extra miner`).

## 3. The hidden benchmark

- **Layout:** `manifests/*.jsonl` plus `raw/`, `pages/`, `ocr/` and `annotations/`. Every document needs `ocr_paths`: the pool owner ships the OCR with the pool, and validators only read it. At start-up the validator stops if any page or OCR file is missing.
- **The exam file.** The subnet owner gives each validator, with the pool, the exam file. Pass it with `--exam-file`. Under contract-v1.3 the validator does not start without it, or with one that is not of the contract. Keep it as private as the pool: a change to it scores the week again, as a change to the contract does.
- **Enough documents.** At start-up the validator checks that the pool can fill a week, and names what it is short of.
- **Don't edit a pool in use**, except between weeks as below. A change to the files of a week's documents, to the exam file or to the contract makes the validator score that week again from its first pack.
- **Changing the pool between weeks (contract-v1.3).** The validator reads `--benchmark` and `--past` again at the next pass whenever one of their manifest files is added, removed or changed, so no restart is needed. Give them as patterns in quotes, which the validator expands itself, so that files added later are found. A new week is drawn from `--benchmark` only. `--past` lists the manifests of documents of weeks already drawn that are no longer in `--benchmark`: they are looked up to score those weeks and never drawn, and one whose annotation file is gone is skipped. A pool that changed but cannot be used (a manifest that cannot be read, a document in both lists, missing page or OCR files, too few documents for a week) is not taken, and is read again at every pass until it can be: weeks already drawn go on with the documents read before, and no new week is drawn until then. Write each manifest whole, to a new file renamed into place, after the files it names, so that a pass never reads half of one.
- **Keep it private.** Use access-controlled storage. Never publish its documents, answers or per-document scores. The status heartbeat (section 7) sends a pack's final score only.

## 4. Run

```bash
python neurons/validator.py --wallet.name validator --wallet.hotkey default \
    --benchmark '/data/hidden/manifests/*.jsonl' --exam-file <exam file> --model-dir /models/Qwen3-VL-8B-Instruct
```

| Option | Default | Meaning |
| --- | --- | --- |
| `--netuid` | the contract's (661) | Subnet id. Alone, it must repeat the contract's: another subnet needs `--network` too |
| `--network` | the contract's (`test`) | `finney`, `test` or `local`. Alone, it must repeat the contract's: another network needs `--netuid` too |
| `--chain-endpoint` | the network's | `ws://` or `wss://` address of your own node of that network; under contract-v1.3 required, and an archive node |
| `--wallet.name`, `--wallet.hotkey`, `--wallet.path` | `default`, `default`, `~/.bittensor/wallets` | The validator's wallet |
| `--benchmark` | required | Manifest files of the hidden pool, or patterns in quotes (section 3) |
| `--past` | none | Contract-v1.3: manifest files, or patterns in quotes, of documents of weeks already drawn that are no longer in `--benchmark`; looked up, never drawn (section 3) |
| `--exam-file` | required under contract-v1.3 | The subnet owner's exam file (section 3) |
| `--model-dir` | required | Local copy of the base model at the pinned revision |
| `--state-dir` | `~/.pecunia/validator/<network>-<netuid>-weeks` (contract-v1.3), `<network>-<netuid>` (contract-v1.1) | State file, and scratch space for downloads |
| `--interval` | 300 | Seconds between passes |
| `--once` | off | Run one pass and exit |
| `--dry-run` | off | Evaluate, but don't set weights |
| `--signer` | none | Unix socket of a signer process (`neurons/signer.py`) that holds the hotkey; the validator then opens no wallet file (section 8) |
| `--check-endpoint` | none | A second node: contract-v1.3 uses the chain's past (paid submissions, the block hash that seeds a week's draw) only where both nodes agree |
| `--status-url` | `$PECUNIA_STATUS_URL`, else none | Address of a status service that gets a heartbeat signed by the hotkey every 30 seconds (section 7); use https, since a heartbeat is signed but not encrypted |
| `--contract` | `contract.json` (contract-v1.3) | The contract: `contract-v1.1.json` for the earlier one |

## 5. What a pass does

### Under contract-v1.3

The rules are those of [weekly.md](weekly.md). At start-up the validator checks that its node still serves the events of a block a week old, and stops if it does not (`… the chain node cannot serve block …`); that the pool holds enough documents for a week; and that its state holds no week before the contract's first. While the contract sets no first week, the competition is closed: a pass reads no receipt and settles nothing, and the log says so at start-up. Before the first week starts a pass reads nothing either. Then each pass:

1. **Receipts:** reads the receipts of paid commitments on the contract's channel in every block not read yet, up to the newest finalized block. A first start reads from the start of the week under way (in the first week, from its start), which takes minutes and logs its progress; after a stop it reads on from where it stopped. Each receipt for at least the fee is a pack in the week of its block, and a hotkey's packs past `submissions_per_day` in a UTC day are refused.
2. **The week's documents:** when a week is first needed, it draws the week's exam and confirmation documents from the pool and keeps them by id.
3. **Settle:** settles each week that has closed once every pack it queued is scored, or at the latest 12 hours after its settle time, when packs not run by then score nothing.
4. **Weights:** sets them when the rate limit allows, at the start of every pass (on their own, so a node error later in the pass does not stop them) and after each settle. The model pool's 20%: the contract's bootstrap hotkey until the first week settles, then the shares of the last week settled, and the bootstrap hotkey again in a week nobody won. The providers' 80%: copied from the weights of the contract's `provider_validator`, the subnet owner's hotkey ([weekly.md](weekly.md) §1, §6). A validator without a validator permit (under Null consensus, every one but the validator with the most stake) works out and sets no weights: it says so once in its log and goes on scoring.
5. **One pack:** takes the first queued pack in the order they were paid. After its grace period it reads the revision's file list and `adapter_config.json`, and refuses a copy of weights another hotkey committed earlier. It downloads the package, checks it against the contract and for altered copies, runs the base model on the week's documents if it has not yet, runs the pack on the exam and, if it is its hotkey's best so far, on the confirmation documents, and deletes the download. Then back to step 1, until no pack is left to try. A pack that has to wait (its grace period, a repo not readable yet, a retry) is tried again 5 minutes later.

Problems caused by the miner (repo private or gone, hash mismatch, oversized files, bad package) score nothing and are not refunded. Failures that may pass (timeouts, lost connections, HTTP 429 and 5xx) are retried; one scores nothing once it has lasted `max_retry_blocks` blocks. Problems on this machine (a full disk, an unreadable benchmark file) are retried until fixed and never count against a miner.

### Under contract-v1.1

Run with `--contract contract-v1.1.json`. Its rounds, evaluation and pay are in [submission-contract.md](submission-contract.md) §5 and §6.

## 6. State and privacy

- **`<state-dir>/state.json`** holds the last three weeks: each week's documents by id, the base model's scores, and every pack with its receipt, status and results. That is detail of the hidden pool: keep it as private as the pool. It is always written `0600`.
- **`<state-dir>/sketches/`** holds a sketch of each package checked for copies, about 130 KB each. Neither is ever pruned, and every check reads all the sketches.
- **One network, subnet and contract per state.** The validator refuses to start with a state written for another one. The default `--state-dir` is per network, netuid and contract.
- **Keep `state.json` and `sketches/` across restarts and upgrades.** Without them a copy can be paid as the original once the original's owner moves on. A new state starts from the week under way, or from the first week if that is later. Until that week settles it puts the model pool's share on the contract's `bootstrap_hotkey`. It also knows only the submitters of the weeks it has read, so until then a model miner the subnet owner's hotkey pays from an earlier week can be copied as a provider: it never gets more than the subnet owner's hotkey gives it ([weekly.md](weekly.md) §6).
- **Consensus and weights.** On mainnet the subnet runs Null consensus: only the weights of the validator with the most stake set the miners' pay, and that is the subnet owner's hotkey. Its last weights stay in force whatever their age (Null has no activity cutoff); with none, the chain splits the miner emission equally over every uid. Every other validator earns dividends by its stake, holds no validator permit and sets no weights (its log says so once), and keeps scoring. Under Yuma consensus every validator with a permit sets weights in every pass the chain's rate limit allows, also while the competition is closed and before any week has settled, so they never go stale: a validator whose weights are older than the chain's activity cutoff no longer counts. Either way, every part with nobody else to pay goes to the contract's `bootstrap_hotkey` (an owner-run miner of the base model, owned by `bootstrap_coldkey`).
- **Downloads** go to `<state-dir>/tmp` and are deleted after each evaluation. A package is not downloaded if that would leave less than 2 GiB free; the validator logs an error and tries again later, and no miner is blamed.

## 7. Operating

- **Run it under a process manager** (systemd, pm2) that restarts it. If the inference engine fails, the validator exits with code 1, and the restart gives it a fresh engine.
- **Logs:** a line per pack queued or refused, per week drawn and settled, per evaluation and per weight update. They carry no document content, but a missing file is named by its path, and failed evaluations log a traceback: keep logs as private as the pool.
- **Status heartbeat:** with `--status-url` (or `PECUNIA_STATUS_URL`) the validator sends a signed heartbeat to that address every 30 seconds and soon after its state changes: the hotkey, the time, the state (`idle`, `evaluating`, `confirming`, `setting_weights` or `error`), the code's version, the evaluation under way (whose submission, documents done of how many) and the last result, which is a submission's final score only. It also carries the last week settled and each hotkey's paid submissions of the UTC day. It is signed by the hotkey after the prefix `pecunia-status-v1:` (`pecunia/status.py`). A heartbeat that fails is logged once and replaced by the next; it never slows the validator.
- **Upgrades:** weight updates carry the code's `VERSION_KEY`. When the subnet owner raises the chain's `weights_version`, older validators can no longer set weights, so upgrade.

## 8. Security

A validator reads files strangers send it and runs them through a large inference engine, on a machine that can set the subnet's weights. What the code does about that:

- **Nothing a miner sends executes.** Only `adapter_config.json` and `adapter_model.safetensors` are downloaded, both read as data with size limits, and checked against the contract before the engine sees them.
- **The engine reads the validator's files, not the miner's.** It is given a folder with the checked weights and an `adapter_config.json` the validator wrote, holding only rank, `lora_alpha`, `use_rslora` and the adapted modules. No other field a miner sets, and no other file (vLLM would fall back to a pickled `adapter_model.bin` if it found one), reaches it.
- **The engine is offline.** `HF_HUB_OFFLINE`, `TRANSFORMERS_OFFLINE`, no usage statistics, no plugins.
- **The base model is the pinned one, hashed** (section 2), and so are the dependencies.

What is up to you:

1. **Keep the hotkey out of the validator's process.** Run `neurons/signer.py` as its own user, the only one that can read the wallet, and the validator as another user with `--signer`:

   ```bash
   # as user pecunia-signer (owns ~/.bittensor/wallets, mode 0700); /run/pecunia is group pecunia, mode 0750
   python neurons/signer.py --socket /run/pecunia/signer.sock --wallet.name validator --wallet.hotkey default
   # as user pecunia (in group pecunia, cannot read the signer's home)
   python neurons/validator.py --signer /run/pecunia/signer.sock --benchmark ... --exam-file ... --model-dir ...
   ```

   The signer sets weights and signs status heartbeats, and nothing else. A flaw in the engine can then at worst set wrong weights while it lasts; it cannot take the key.
2. **Contain the validator.** Run it in a container or under a systemd unit with no other network than the chain node, Hugging Face and, with `--status-url`, the status service, a read-only base model and code, and write access to `--state-dir` only: for example `ProtectSystem=strict`, `ReadWritePaths=<state-dir>`, `PrivateTmp=yes`, `NoNewPrivileges=yes`. Never as root: it warns if it is.
3. **Never put the coldkey on this machine.** Only the hotkey is needed, and with a signer only the signer has it.
4. **Use a node you trust**, `--chain-endpoint` your own, and `--check-endpoint` a second one run by someone else: a node that lied about the past could, under contract-v1.3, hide or invent paid submissions, or change a week's documents.

## 9. Dry run without a chain, Hugging Face or a GPU

```bash
python neurons/validator.py --netuid 1 --benchmark '<pool>/manifests/*.jsonl' --exam-file <exam file> \
    --fake-chain chain.json --local-hub hub/ --echo-engine --once --state-dir /tmp/pecunia-dry-run
```

`--fake-chain` reads neurons and commitments from a JSON file, `--local-hub` fetches adapters from a folder, and `--echo-engine` answers with the ground truth instead of running a model. It checks that the pool loads and that its page and OCR files exist; it does not touch the chain, the wallet, Hugging Face or the model. `--echo-engine` and `--local-hub` are refused without `--fake-chain` or `--dry-run`, so a dry run never sets real weights. Its state stays apart from the real validator's: with `--fake-chain` the default `--state-dir` is `~/.pecunia/validator/fake-<netuid>`, and with `--dry-run`, `--echo-engine` or `--local-hub` on a real network it is `~/.pecunia/validator/<network>-<netuid>-dry-run` (with `-weeks` after the netuid under contract-v1.3). Under contract-v1.3 the fake chain's file also lists the receipts of paid commitments, under `paid`.

## Troubleshooting

| Message | Meaning |
| --- | --- |
| `weights not set: the rate limit allows them again in N blocks` | Weights were set recently; a later weighing sets them |
| `weights not set: hotkey … holds no uid on subnet N` | The validator's hotkey is not registered on the subnet |
| `setting weights failed: …` | The chain refused the update, for example for a missing validator permit or too little stake; evaluations go on and the next weighing tries again |
| `…; a problem on this machine, retrying next pass` | A full disk, an unreadable benchmark file or no usable HTTP setup: fix it; no miner is penalised meanwhile |
| `ignoring the commitment of …: not a valid Pecunia commitment` | That hotkey's on-chain commitment cannot be parsed; its earlier package is dropped |
| `contract-v1.3 needs another release of this code: …` | The contract names a scorer, prompt or schema version this code does not implement: upgrade |
| `… holds the state for …, not …: use another --state-dir` | The state file belongs to another network or subnet |
| `the contract cannot be used: … is contract-v…, and this release of the code runs …` | The contract file and the code are of different releases: use the contract file that came with the code |
| `--netuid … needs --network as well: …` (or `--network … needs --netuid as well`) | Name both to leave the contract's subnet, or neither to use it |
| `the competition is closed: contract-v1.3 sets no first week, so no submission is read and no week settles` | Nothing to do until a contract sets the first week; the validator idles meanwhile |
| `contract-v1.3 reads paid submissions from the events of past blocks, and the chain node cannot serve block …` | The node keeps only recent state: use an archive node of your own |
| `the pool has too few … invoices for a week: …` | Add the documents the message names |
| `document … of the week is no longer in the pool: put it back, or the week cannot be scored` | A document the week drew is in neither `--benchmark` nor `--past` |
| `the pool on disk changed but cannot be used: …` | A manifest file of `--benchmark` or `--past` changed, and the pool it gives cannot be used (the message says why): weeks already drawn go on; fix the files, and a later pass takes them |
| `week … is not drawn: the pool on disk changed and cannot be used (…)` | A new week started while the pool cannot be used: the pass stops there until the pool is fixed |
| `the week's documents or the contract changed: every score of the week is worked out again` | Their files or the contract changed since the week's scores were worked out |
| `… paid for submission 4 of a day that allows 3: refused, and not refunded` | A pack over the daily limit |
| `… paid for a commitment that names no package: it scores nothing` | The paid text is not a valid commitment, or a second payment of that hotkey in the same block replaced it |
| `week …: N packs were not run before it had to settle; they score nothing` | The queue was longer than the validator could run by 12 hours past the settle time |
| `week … settles after its settle time, …` | The validator was behind: it was down, or the queue was long |
| `week … settled: no hotkey beats the base model by the margin; no model miner is paid until a week has winners` | Nobody won the week: the model pool's weights go to the contract's `bootstrap_hotkey` |
| `weights set: … (…; the providers' part: copied from the provider validator, uid N: K uids)` | The model pool's part and why, then the providers' part: copied from the subnet owner's hotkey, or `the bootstrap hotkey's` while there is none, it holds no uid, has no weights on chain or pays no provider, and on the subnet owner's hotkey itself, which sets that part from its own list |
| `the bootstrap hotkey … holds no uid on the subnet …` | The contract's bootstrap hotkey is not registered, or has left: what it would receive goes to the other part (the providers, or the model winners). Tell the subnet owner |
| `the bootstrap hotkey … is owned by coldkey …, not by the contract's bootstrap_coldkey …` | Another coldkey registered the bootstrap hotkey: it is never paid, and what it would receive goes to the other part. Tell the subnet owner |
| `the bootstrap hotkey … belongs to the subnet owner's coldkey …` | The chain would withhold its emission: what it would receive goes to the other part. The subnet owner must name a hotkey on another coldkey |
| `the chain refuses this release's weights: the subnet owner raised weights_version …` | A newer release is required, for example the one that opens the competition: upgrade and use its contract |
| `the provider validator … holds no uid on the subnet …` | The contract's `provider_validator` is not registered: the providers' part goes to the bootstrap hotkey. Tell the subnet owner |
| `the provider validator … has no weights on chain …` | The subnet owner's hotkey has not set weights yet (on a commit-reveal subnet: none revealed yet): the providers' part goes to the bootstrap hotkey until it has |
| `neither part of the weights has anybody to pay: no weights are set` | No week has winners, the bootstrap hotkey cannot be paid and there is no provider to copy: no weights are set, and the chain keeps the last ones (under Yuma, until the activity cutoff). Tell the subnet owner |
| `this hotkey holds no validator permit …` | Expected under Null consensus for every validator but the one with the most stake, and under Yuma for one outside the top by stake: it sets no weights and keeps scoring. Logged once, and again with `holds a validator permit again` if it gets one |
| `the subnet owner's hotkey holds no validator permit: another validator decides the miners' pay …` | Logged on every pass by the subnet owner's hotkey or the contract's `provider_validator` when the chain refuses its weights for want of a permit: under Null consensus another validator now holds the most stake and decides the miners' pay. That hotkey always tries to set weights, since under Yuma the chain takes the owner's weights without a permit. Tell the subnet owner at once |
| `setting the weights failed; scoring goes on` | A chain read for the weights failed (for example the subnet owner's hotkey's weights): the last weights set stay in force, scoring goes on, and the next try sets them |
| `the two chain nodes disagree about …` | The `--check-endpoint` node and the main one disagree about a receipt or a block hash: check both |
| `… holds Qwen/Qwen3-VL-8B-Instruct at …, but the contract pins …` | The model directory holds another revision: download the pinned one |
| `N page or OCR files of the benchmark are missing` | Fix the pool before starting |
| `--exam-file is required` | Under contract-v1.3: pass the exam file that came with the pool (section 3) |
| `the exam file cannot be used: …` | It is missing, or not the exam of this contract: ask the subnet owner for the current one |
| `no exam file is loaded` | Code that draws a week ran without the exam file: pass `--exam-file` |
| Exit with `the inference engine failed` | vLLM or the GPU failed; the process manager should restart the validator |
