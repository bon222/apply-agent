<!-- SAMPLE PLACEHOLDER — fictional profile for Alex Chen. Replace with real data before use. -->
# Work Experience

## Data Scientist — Stripe (Aug 2024 – present, San Francisco CA)

- Team: Fraud and Risk ML, within Stripe's broader Risk organisation
- Role level: IC2 Data Scientist (entry-level full-time hire, direct from internship pipeline)
- Manager: Senior Staff Data Scientist with background in financial fraud systems
- Team size: 8 data scientists, 6 ML engineers, embedded in a larger 40-person risk pod
- Work environment: hybrid (3 days in-office), fast-paced, high ownership culture — expected to own models end-to-end from ideation through monitoring
- Primary responsibility: building, deploying, and maintaining ML models that detect fraudulent card transactions in real time
- Designed and shipped a gradient boosting ensemble (LightGBM) for card-present fraud detection, replacing a rules-based system; AUC improved from 0.91 to 0.947
- Reduced false positive rate by 23% on the consumer card portfolio, saving an estimated $2.1M annually in unnecessary transaction declines
- Built a real-time feature pipeline on top of Kafka and Flink that processes 15 million transaction events per day with p99 latency under 80ms
- Implemented a feature store layer using Redis for low-latency feature serving during model inference
- Collaborated with the Risk Operations team to design a human-review routing system that prioritises ambiguous model predictions for analyst review
- Led a quarter-long project to detect merchant-side collusion fraud — a previously unmonitored fraud vector — using graph-based anomaly detection (PyG / GraphSAGE)
- Presented findings from the collusion fraud project to the VP of Risk and received approval to productionise the approach in Q1 2025
- Owns model monitoring dashboards in Looker; set up automated drift alerts using Evidently AI
- Participates in weekly on-call rotation for risk model degradation incidents
- Mentors one junior analyst on Python best practices and ML fundamentals
- Primary stack: Python, LightGBM, PyTorch, Kafka, Flink, Spark, Redis, Snowflake, dbt, MLflow, Kubernetes, Docker, Looker

## Machine Learning Engineer Intern — Figma (Jun 2023 – Sep 2023, San Francisco CA)

- Team: Design Intelligence — a small research-to-product ML team focused on AI-assisted design features
- Manager: Principal MLE who had previously built ML infrastructure at Airbnb
- Team size: 5 MLEs, 2 researchers, 3 PMs — cross-functional and fast-moving
- Work environment: on-site three days per week; collaborative, design-centric culture with strong emphasis on product intuition alongside technical skill
- Primary project: ML-powered design component recommendation — suggesting relevant Figma components to designers based on the surrounding design context
- Fine-tuned a vision-language model (CLIP-based) to embed design component screenshots and their semantic labels into a shared vector space
- Built a nearest-neighbour retrieval layer using Faiss to serve component recommendations at under 20ms per query
- Shipped the feature to 5% of Pro users in an A/B test; measured a 14% increase in component reuse rate versus the control group
- Worked directly with Figma's design systems team to validate that recommended components matched community standards
- Contributed to the team's internal model registry and experiment tracking setup (MLflow + internal tooling)
- Wrote a post-internship technical write-up that became part of the team's onboarding docs
- Received a return offer; declined to explore other opportunities
- Stack: Python, PyTorch, CLIP, Faiss, FastAPI, Docker, GCP (Vertex AI, GCS), MLflow

## Data Science Intern — Brex (Jun 2022 – Sep 2022, Remote / San Francisco CA)

- Team: Analytics and Data Science, within the Finance and Risk org
- Manager: Senior Data Scientist with background in credit risk
- Work environment: fully remote (COVID-era policy still in effect); structured weekly check-ins, async-heavy Slack culture
- Primary project: customer churn prediction model for Brex's SMB card product
- Conducted exploratory analysis on 18 months of customer transaction and product usage data in Snowflake; identified three leading indicators of churn not previously tracked
- Built a logistic regression baseline and an XGBoost model; XGBoost achieved AUC 0.84 on holdout data
- Collaborated with the customer success team to design an intervention playbook triggered by the model's churn probability scores
- Model was deployed to production at end of internship and monitored by the full-time team
- Built a customer health score dashboard in Looker consumed daily by account managers
- Wrote internal documentation covering the feature engineering pipeline and model retraining cadence
- Presented results to the Data Science Director and Head of Customer Success at end-of-summer showcase
- Stack: Python, pandas, scikit-learn, XGBoost, Snowflake, dbt, Looker, Airflow

## Software Engineering Intern — Luminary Data (Jun 2021 – Aug 2021, Remote)

- Small B2B data infrastructure startup (Series A, ~30 employees) focused on automated data quality monitoring
- Team: 3 engineers total on the core product; worked directly with the CTO
- Work environment: fully remote; high autonomy, minimal structure — learned to self-manage and ask for help proactively
- First serious engineering internship; came in with strong academic CS background but limited production experience
- Primary project: built a configurable anomaly detection module for time-series data quality metrics
- Implemented Z-score and IQR-based statistical detectors alongside a simple seasonal decomposition approach (statsmodels)
- Exposed detectors through a REST API endpoint built in Flask; wrote OpenAPI documentation for the endpoint
- Added unit tests covering all detector code paths (pytest); increased overall backend test coverage from 41% to 67%
- Fixed several bugs in the data ingestion pipeline related to timezone handling in pandas datetime operations
- Participated in daily standups and weekly sprint planning — first exposure to Agile in a real team
- Stack: Python, Flask, pandas, statsmodels, pytest, PostgreSQL, Docker, GitHub Actions

## Undergraduate Research Assistant — UCSD NLP Lab (Jan 2022 – Jun 2024)

- Supervised research role under Professor Julian McAuley (see Education for full detail)
- 10 hours per week during academic year, 30 hours per week during summers
- Responsibilities included literature review, dataset curation, model training, and experiment analysis
- Maintained shared Python codebase for NLP experiments; enforced code review standards within the team
- Trained and evaluated transformer models on university GPU cluster (4x A100 nodes)
- Contributed to one published workshop paper and one in-progress full-paper submission
