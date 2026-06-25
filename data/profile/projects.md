<!-- SAMPLE PLACEHOLDER — fictional profile for Alex Chen. Replace with real data before use. -->
# Projects

## Real-time Misinformation Detection System (Senior Capstone, 2023–2024)

- Built a production-grade system to classify social media text as misinformation or credible in real time
- Motivation: existing fact-checking tools required human review and had latency measured in hours; wanted ML inference in the critical path at sub-second speed
- Fine-tuned RoBERTa-base on 120k labelled claims drawn from PolitiFact, LIAR dataset, and a custom-scraped Twitter corpus
- Why RoBERTa over GPT-style decoder: encoder-only models fine-tune faster and serve cheaper for classification; RoBERTa's training data and robustness to noise suited social media text better than BERT
- Training: AdamW optimiser, learning rate 2e-5 with linear warmup over first 10% of steps, 4 epochs; trained on 2x A100 via university cluster
- Inference pipeline: posts arrive via a simulated Kafka topic, consumed by a FastAPI worker pool; model served with ONNX Runtime for 3x throughput over pure PyTorch
- Added SHAP token-level explanations rendered as a simple React highlight UI — deliberate choice to make model decisions auditable, not a black box
- Deployed on university Kubernetes cluster; held 2,000 req/s in k6 load tests at p95 < 90ms
- Final model: F1 0.89 on held-out test set; false positive rate 6.2%
- Won Best Senior Capstone Project in the ML track
- Stack: Python, PyTorch, HuggingFace Transformers, ONNX Runtime, Kafka, FastAPI, SHAP, React, Kubernetes, Helm

## Aspect-Aware Review Helpfulness Predictor (NLP Lab Research, 2022–2023)

- Predicts whether an Amazon product review will be voted "helpful" by future readers
- Problem framing: prior work treated helpfulness as a purely text-length or sentiment problem; hypothesised that aspect coverage (does the review discuss the right product attributes?) was the dominant signal
- Dataset: 2.8M Amazon reviews across electronics and home categories; filtered to reviews with >10 helpfulness votes for reliable labels
- Architecture: dual-encoder — one BERT branch encodes the review text; a second branch encodes the product's known aspects (extracted from the product listing using spaCy NER); a cross-attention layer fuses them
- Why dual-encoder: allows the model to explicitly compare what the review covers versus what the product actually has, rather than relying on implicit co-occurrence patterns in a single encoder
- Outperformed single-encoder BERT baseline by 4.3 F1 points on held-out test set
- Paper accepted at ACL 2023 Workshop on Document-Grounded Dialogue and Conversational QA
- Stack: Python, PyTorch, HuggingFace Transformers, spaCy, pandas, Weights & Biases, SLURM (for cluster job scheduling)

## PortfolioLens — Personal Finance Dashboard (Personal Project, 2024)

- Full-stack web app that aggregates brokerage accounts, crypto wallets, and bank accounts into a single live net-worth dashboard
- Motivation: wanted one view across Fidelity, Coinbase, and a checking account; existing apps (Mint, Personal Capital) had stale sync and poor crypto support
- Backend: FastAPI + SQLAlchemy; pulls data from Plaid API (bank/brokerage) and CoinGecko API (crypto prices); refreshes on a 15-minute cron
- Why FastAPI over Flask: native async support was necessary for concurrent API calls to three different data sources without blocking
- Database: PostgreSQL with a time-series partitioned table for historical balance snapshots; chose Postgres over a dedicated time-series DB to avoid operational complexity at personal-project scale
- Frontend: React with Recharts for the charts; deliberately minimal, no UI framework — wanted to own the CSS
- Authentication: JWT-based auth with refresh tokens; secrets stored in environment variables, never hardcoded
- Deployed on a personal VPS (Hetzner) behind an Nginx reverse proxy with Let's Encrypt TLS
- Stack: Python, FastAPI, SQLAlchemy, PostgreSQL, React, Recharts, Plaid API, Docker, Nginx

## Semantic Job-to-Candidate Matcher (Personal Project, 2024)

- A tool that takes a raw job posting URL and a candidate's profile and returns a structured fit report with per-requirement coverage
- Direct predecessor to the MCP server built in this project
- Built to understand the limits of keyword-based matching (nearly every resume tool) compared to semantic similarity
- Embedding: sentence-transformers all-MiniLM-L6-v2 for both job requirement sentences and profile chunks
- Requirement extraction: regex + keyword heuristics to isolate requirement lines from prose; found that bullet-point detection alone missed ~30% of requirements in narrative postings, necessitating the keyword fallback
- Similarity scoring: cosine similarity; tuned the threshold empirically on 20 hand-labelled job/profile pairs; settled on 0.35 as the point that minimised false "covered" classifications
- Learned from this project that retrieval granularity matters more than model size — chunking profiles at sentence level rather than paragraph level improved recall by ~18%
- Stack: Python, sentence-transformers, Chroma, httpx, BeautifulSoup, FastAPI

## Fraud Signal Explorer — Graph-Based Merchant Collusion Detection (Work Project, 2025)

- Detected coordinated fraud rings between merchants sharing cardholders, unusual transaction timing patterns, or suspicious refund sequences
- Problem motivation: existing Stripe fraud models treated each transaction independently; merchant collusion leaves weak per-transaction signals but strong graph-level patterns
- Modelled transactions as a bipartite graph: merchant nodes and cardholder nodes, edges weighted by transaction frequency and shared refund patterns
- Applied GraphSAGE (from PyTorch Geometric) with a two-hop neighbourhood aggregation; trained on labelled collusion cases from the Risk Operations team
- Why GraphSAGE over full-graph GCN: inductive learning allows scoring new merchants not seen during training, which is essential for fraud where new merchants enter daily
- Precision 0.78, Recall 0.71 on a held-out labelled set of confirmed collusion cases (small label set — 340 cases — required careful cross-validation)
- Presented to VP of Risk; approved for productionisation Q1 2025
- Stack: Python, PyTorch Geometric, NetworkX, Spark (for graph construction at scale), Snowflake, MLflow

## Distributed Log Anomaly Detector (Personal Project, 2023)

- CLI tool that ingests server log files, learns a baseline of normal log-line distributions, and alerts on statistical anomalies
- Built after debugging a production incident at Brex where the anomaly was visible in logs but no alerting existed for that pattern
- Log parsing: custom regex patterns per log format (Apache, nginx, structured JSON logs); falls back to unstructured line tokenisation
- Anomaly detection: online sliding-window statistics (mean/std on rolling 5-minute windows); flags lines whose token frequency deviates >3σ from baseline
- Why statistical rather than ML-based: in a CLI tool for personal/small-team use, a model that requires training data and a GPU is a significant barrier; statistical methods are explainable and need no setup
- Outputs a colour-coded terminal report and optionally posts to a Slack webhook
- Published on GitHub; 180 stars, used by two small engineering teams
- Stack: Python, click (CLI), rich (terminal formatting), pytest, GitHub Actions (CI)

## Kaggle — IEEE-CIS Fraud Detection (2022, Top 12%)

- Solo competition entry on a real anonymised dataset of 590k credit card transactions (Vesta Corporation data)
- Placed in the top 12% out of 6,351 teams
- Approach: heavy feature engineering first — time-based aggregations (transaction count per card in last 1h, 24h, 7d), card velocity features, device fingerprint consistency flags
- Why feature engineering over raw deep learning: tabular fraud data has known structured signals; tree models with good features consistently outperform neural nets on this problem class
- Ensemble: LightGBM + XGBoost stacked with logistic regression meta-learner; stacking added 0.003 AUC over the best single model
- Used Optuna for hyperparameter optimisation; ran 200 trials overnight on a rented Lambda Labs GPU instance
- Documented approach in a Kaggle notebook with 340 upvotes
- Stack: Python, LightGBM, XGBoost, scikit-learn, Optuna, pandas, numpy

## Tiny Transformer — From Scratch Implementation (Personal Project, 2023)

- Implemented a GPT-style autoregressive transformer from scratch in pure PyTorch (no HuggingFace)
- Motivation: wanted to deeply understand attention, positional encoding, and the training loop before relying on library abstractions
- Implemented: multi-head self-attention, causal masking, learned positional embeddings, layer norm, residual connections, weight tying between token embedding and output projection
- Trained a small model (6 layers, 6 heads, 384-dim, ~10M params) on TinyShakespeare dataset; achieved perplexity of 4.8 after 5k steps on a single RTX 3090
- Wrote a 3,000-word blog post explaining each component; post received 1,200 reads on personal blog
- Why build from scratch: reading papers and using libraries gives surface understanding; reimplementing forced engagement with every design choice
- Stack: Python, PyTorch, numpy, matplotlib (for loss curves and attention visualisations)

## UCSD Course Scheduler — Constraint Satisfaction Solver (Academic Project, 2022)

- Automated UC San Diego course schedule generator that satisfies hard constraints (time conflicts, unit caps, prerequisite chains) and optimises soft preferences (preferred professors, minimise 8am classes)
- Motivated by frustration with UCSD's WebReg UI which gives no optimisation help
- Modelled as a constraint satisfaction problem; implemented backtracking search with forward-checking and degree heuristic for variable ordering
- Scraped course listings from the UCSD public API; cached responses in SQLite to avoid hammering the endpoint
- Added a simple priority queue of soft preferences scored by Rate My Professor data (scraped with permission)
- Shared in the UCSD CS Discord; used by ~200 students in the quarter it was released
- Stack: Python, sqlite3, requests, BeautifulSoup, click

## Multi-modal Recipe Recommender (Hackathon Project, 2022 — 1st place)

- Built in 24 hours at Hack at UCSD; won 1st place in the AI/ML track
- Given a photo of ingredients in your fridge, returns ranked recipe recommendations with a shopping list for missing items
- Ingredient detection: fine-tuned YOLOv5 on a custom-labelled dataset of ~2,000 fridge photos (crowdsourced from teammates and friends the night before)
- Why YOLO over a classification model: need bounding boxes and multiple detections per image, not just a single class label
- Recipe matching: embedded recipe ingredient lists using TF-IDF; computed cosine similarity to the detected ingredient set to rank recipes
- Frontend: React Native prototype (iOS only); camera feed fed directly to a FastAPI inference endpoint
- Built and deployed end-to-end in 24 hours; demo was live on a Render free tier
- Stack: Python, PyTorch, YOLOv5, FastAPI, scikit-learn, React Native, Render

## MLflow Experiment Dashboard Extension (Open Source Contribution, 2023)

- Contributed a feature to the MLflow open-source project: a run-comparison radar chart for visualising multiple experiments across N metrics simultaneously
- Identified the gap while doing experiment tracking at UCSD NLP Lab — comparing 6 models across 8 metrics in the existing table UI was tedious
- Submitted a GitHub issue, discussed the design with maintainers, then implemented the feature in the MLflow React frontend
- PR merged after two rounds of review; feature shipped in MLflow 2.9
- Learned to navigate a large open-source codebase and meet an external team's code standards
- Stack: TypeScript, React, Plotly.js, Python (backend API changes)
