<div align="center">

# ⚡ Smart-Mail OS

**AI-Powered Multi-User Email Triage, Task Management & Direct Reply Workspace**

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Django](https://img.shields.io/badge/Django-5.x-092E20?style=for-the-badge&logo=django&logoColor=white)](https://www.djangoproject.com/)
[![PyTorch](https://img.shields.io/badge/PyTorch-DistilBERT-EE4C2C?style=for-the-badge&logo=pytorch&logoColor=white)](https://pytorch.org/)
[![Hugging Face](https://img.shields.io/badge/Hugging%20Face-Transformers-FFD21E?style=for-the-badge&logo=huggingface&logoColor=black)](https://huggingface.co/)
[![Gemini API](https://img.shields.io/badge/Google-Gemini%20API-4285F4?style=for-the-badge&logo=google&logoColor=white)](https://ai.google.dev/)
[![License: MIT](https://img.shields.io/badge/License-MIT-10B981?style=for-the-badge)](LICENSE)

*Connect your Gmail via App Password to automatically classify incoming mail locally with a distilled DistilBERT model, track extracted action items side-by-side, draft structured responses with Gemini, and send threaded replies directly from the browser.*

</div>

---

## 📸 Interface Preview

> Add screenshots of your running workspace to `docs/screenshots/` and update the paths below.

| Command Workspace (Split Inbox + Action Dock) | Email Detail & Gemini Reply Studio |
| :---: | :---: |
| ![Dashboard](docs/screenshots/dashboard.png) | ![Email Detail](docs/screenshots/email_detail.png) |

---

## ✨ Key Features

- **Local 5-Class Intent Triage (`Offer` · `Report` · `Support` · `Request` · `Spam`):** Runs a locally fine-tuned `distilbert-base-uncased` student model distilled from `MoritzLaurer/deberta-v3-base-zeroshot-v2.0` across 4 real-world email corpora—zero external API cost for classification.
- **Sentiment & Priority Scoring:** Computes message polarity (`-1.0` to `+1.0`) via `TextBlob` and flags urgent threads automatically based on urgency cues and negative sentiment thresholds.
- **Manual Spam Recovery (`↩ Not Spam`):** Reclassifies false-positive quarantined emails into their highest-confidence legitimate category by masking the `Spam` logit at inference time.
- **Structured Gemini Reply & Task Extraction:** Uses the `google-genai` SDK (`gemini-3.5-flash-lite`) with strict JSON schema + Pydantic validation to generate a TL;DR summary, contextual draft reply, and itemized follow-up tasks in one call.
- **Direct Threaded Gmail SMTP Sending:** Edit and dispatch replies directly from the detail view over `smtp.gmail.com:465` with `In-Reply-To` and `References` headers preserved for Gmail threading.
- **Batched Non-Destructive IMAP Sync:** Uses `imaplib` with `BODY.PEEK[]` header scanning to pull unsynced emails in batches without marking unread Gmail messages as read.
- **Split-Screen Action Dock & Global Task Manager:** Manage AI-extracted and manually added tasks from the pinned dashboard sidebar or the dedicated `/tasks/` management board.
- **Multi-User Isolation & Session Security:** Auto-provisions accounts on login, stores 16-character Gmail App Passwords strictly inside server-side Django sessions, and scopes all `EmailRecord` and `ActionItem` queries to `request.user`.
- **Zero-Framework Glassmorphism UI:** Built with Django Templates, CSS custom properties, and vanilla JavaScript (`DOMParser` SPA-style DOM swapping, event delegation, and live toast feedback).

---

## 🏗️ System Architecture

```mermaid
flowchart LR
    U[User Browser<br/>AJAX + DOMParser UI] -->|Login + 16-char App Password| AUTH[Django Auth &<br/>Encrypted Session]
    U -->|Sync Mailbox| IMAP[imaplib IMAP4_SSL<br/>BODY.PEEK Batched Fetch]
    IMAP --> DB[(Relational DB<br/>Scoped to request.user)]
    IMAP --> CLF[Local Classifier<br/>Fine-Tuned DistilBERT + TextBlob]
    CLF -->|Intent, Sentiment, Priority| DB

    U -->|Generate Reply| GEM[Google Gemini API<br/>Structured JSON + Pydantic]
    GEM -->|Summary, Draft, ActionItems| DB

    U -->|Send Reply| SMTP[smtplib SMTP_SSL :465<br/>Threaded Reply Dispatch]
    SMTP -->|Gmail Delivery| EXT[Recipient Inbox]
```

### Offline Knowledge Distillation Pipeline

```mermaid
flowchart LR
    D1[Enron Spam] --> POOL[Deduplicated &<br/>URL-Cleaned Pool]
    D2[Customer Support Tickets] --> POOL
    D3[Multiclass Emails] --> POOL
    D4[Phishing Email Dataset] --> POOL
    POOL -->|Batched FP16<br/>Conf >= 0.65| T[Teacher Model<br/>DeBERTa-v3 Zero-Shot v2.0]
    T --> CSV[Balanced Real Dataset<br/>ml/diverse_real_emails.csv]
    CSV -->|FP16 · MaxLen 256| S[Student Model<br/>distilbert-base-uncased]
    S --> ART[ml/saved_intent_model/]
```

---

## 🛠️ Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend & ORM** | Python 3.10+, Django, SQLite / PostgreSQL |
| **Mail Protocols** | Python `imaplib` (`IMAP4_SSL`), `smtplib` (`SMTP_SSL`), `email.message` |
| **ML / NLP (Local)** | PyTorch (CUDA FP16 / CPU), Hugging Face `transformers`, `datasets`, `scikit-learn`, `TextBlob` |
| **Generative AI** | `google-genai` SDK (`gemini-3.5-flash-lite`), Pydantic |
| **Frontend** | Django Templates, Modern CSS3 (Glassmorphism), Vanilla JavaScript (Fetch API + `DOMParser`) |

---

## 📂 Project Structure

```text
smart-mail-os/
├── config/
│   ├── settings.py                  # Django config, LOGIN_URL, GEMINI_API_KEY
│   └── urls.py                      # Root URLconf (/admin/ + frontend routes)
├── core/
│   ├── models.py                    # EmailRecord, EmailMetadata, GeneratedReply, ActionItem
│   └── admin.py                     # Django Admin registrations
├── frontend/
│   ├── urls.py                      # Workspace, auth, email, and task AJAX routes
│   ├── views.py                     # Multi-user scoped views, IMAP sync, SMTP dispatch
│   └── templates/frontend/
│       ├── base.html                # Aurora glassmorphism OS shell & AJAX helpers
│       ├── login.html               # App Password onboarding guide & login gateway
│       ├── dashboard.html           # Split-screen Inbox Stream + pinned Action Dock
│       ├── email_detail.html        # Gemini Reply Studio, diagnostics & SMTP send
│       └── tasks.html               # Dedicated Global Task Manager
├── processing/
│   ├── classifier.py                # Lazy-loaded local DistilBERT + TextBlob inference
│   └── llm_gemini.py                # Synchronous Gemini structured JSON reply & task extractor
├── ml/
│   ├── build_diverse_dataset.py     # Multi-corpus loader + DeBERTa-v3 teacher pseudo-labeling
│   ├── train_student.py             # DistilBERT FP16 fine-tuning script
│   └── saved_intent_model/          # Saved fine-tuned weights & tokenizer (generated locally)
└── manage.py
```

---

## 🧠 ML Pipeline & Datasets

To avoid overfitting on synthetic templates, the local classifier is trained via **teacher–student knowledge distillation** over four public Hugging Face email datasets:

| Dataset | Coverage | Role |
| :--- | :--- | :--- |
| [`SetFit/enron_spam`](https://huggingface.co/datasets/SetFit/enron_spam) | Corporate threads & email spam | Workplace `Request`/`Report`/`Offer` + `Spam` |
| [`Tobi-Bueck/customer-support-tickets`](https://huggingface.co/datasets/Tobi-Bueck/customer-support-tickets) | Multi-department business tickets | `Support`, `Report` (incidents), `Request`, `Offer` (sales) |
| [`imnim/multiclass-email-classification`](https://huggingface.co/datasets/imnim/multiclass-email-classification) | Job applications, finance, events, personal, promos | Real-world personal & job-search diversity |
| [`zefang-liu/phishing-email-dataset`](https://huggingface.co/datasets/zefang-liu/phishing-email-dataset) | Safe emails & credential-harvesting phishing | Modern phishing `Spam` + ham variety |

### Student Training Configuration (`ml/train_student.py`)
- **Base Model:** `distilbert-base-uncased`
- **Preprocessing:** URL replacement (`[LINK]`), whitespace normalization, deduplication, `Subject: ...\nBody: ...` format
- **Hyperparameters:** `MAX_LEN=256`, `BATCH_SIZE=8`, `GRAD_ACCUM=2` (effective batch size `16`), `EPOCHS=4`, `LR=2.5e-5`, AdamW + linear warmup
- **Hardware Footprint:** Runs comfortably on a 4GB VRAM GPU using PyTorch AMP (`FP16`)

---

## 🚀 Getting Started

### 1. Clone the Repository

```bash
git clone [https://github.com/mukund0715-collab/smart-mail-os.git](https://github.com/mukund0715-collab/smart-mail-os.git)
cd smart-mail-os
```

### 2. Create a Virtual Environment & Install Dependencies

```bash
python -m venv venv

# Windows
venv\Scripts\activate

# macOS / Linux
source venv/bin/activate
```

Install the required packages (install CUDA-enabled PyTorch first if using an NVIDIA GPU):

```bash
pip install django torch transformers datasets scikit-learn sentencepiece protobuf textblob google-genai pydantic python-dotenv
```

### 3. Configure Environment Variables

Create a `.env` file in the project root (or set these in `config/settings.py`):

```env
SECRET_KEY=your-django-secret-key
DEBUG=True
GEMINI_API_KEY=your-google-gemini-api-key
IMAP_HOST=imap.gmail.com
```

Verify that `config/settings.py` defines:

```python
LOGIN_URL = "/login/"
```

### 4. Apply Database Migrations

```bash
python manage.py makemigrations
python manage.py migrate
```

### 5. Build the Dataset & Train the Local Model

```bash
# Step 1: Download corpora and auto-label with DeBERTa-v3 teacher
python ml/build_diverse_dataset.py

# Step 2: Fine-tune DistilBERT student and export to ml/saved_intent_model/
python ml/train_student.py
```

### 6. Launch the Workspace

```bash
python manage.py runserver
```

Open **`http://127.0.0.1:8000/`** — unauthenticated visitors are routed straight to `/login/`.

---

## 🔐 Connecting Gmail (App Password Setup)

Smart-Mail OS never asks for your primary Google account password. Instead, it connects using a revocable 16-character **Google App Password**:

1. Enable **2-Step Verification** in your [Google Account Security Settings](https://myaccount.google.com/security).
2. Open [Google App Passwords](https://myaccount.google.com/apppasswords), enter a label (e.g., `Smart-Mail`), and click **Create**.
3. On the Smart-Mail OS login page, enter your **Gmail address**, create a **Workspace Password**, and paste the **16-character App Password** (spaces are stripped automatically).

---

## 📡 Key Routes & AJAX Endpoints

| Endpoint | Method | Description |
| :--- | :---: | :--- |
| `/login/` · `/logout/` | `GET / POST` | Multi-user authentication & session App Password capture |
| `/` | `GET` | Split-screen Command Inbox (`?folder=`, `?intent=`, `?sort=`) |
| `/tasks/` | `GET` | Dedicated Global Task Manager (`?status=all\|pending\|completed`) |
| `/fetch-now/` | `POST` | Batched IMAP sync + synchronous DistilBERT & TextBlob classification |
| `/emails/<pk>/` | `GET` | Email detail view, ML diagnostics, and Gemini Reply Studio |
| `/emails/<id>/generate/` | `POST` | Runs Gemini structured extraction for summary, tasks, and reply draft |
| `/emails/<id>/reply/` | `POST` | Saves draft edits or marks a reply approved |
| `/emails/<id>/send/` | `POST` | Dispatches a threaded reply directly via Gmail SMTP (`465`) |
| `/emails/<id>/not-spam/` | `POST` | Reclassifies a quarantined email into its top non-spam category |
| `/emails/<id>/delete/` | `POST` | Permanently deletes a user's email and cascading tasks |
| `/actions/create/` | `POST` | Creates a manual task from the sidebar or Task Manager |
| `/actions/<id>/toggle/` | `POST` | Toggles task completion state via AJAX |
| `/actions/<id>/delete/` | `POST` | Deletes a task item |

---

## 🔧 Utility & Maintenance Commands

**Verify local model loading from disk:**
```bash
python manage.py shell -c "
from processing import classifier
print(classifier.classify_email_local('Interview Invite - ML Engineer', 'Please share your slots for tomorrow at 3 PM.'))
print('Loaded from disk:', classifier._model is not None)
"
```

**Force-reclassify all stored emails (after retraining or installing `textblob`):**
```bash
python manage.py shell -c "
from core.models import EmailRecord, EmailMetadata
from processing.classifier import classify_email_local

for r in EmailRecord.objects.all():
    intent, sentiment, urgent = classify_email_local(r.subject or '', r.raw_body or '')
    EmailMetadata.objects.update_or_create(
        email=r,
        defaults={'intent_category': intent, 'sentiment_score': sentiment, 'priority_flag': urgent},
    )
print('Done.')
"
```

---

## 📄 License

Distributed under the MIT License. See [`LICENSE`](LICENSE) for details.

## 👤 Author

**Mukund Gumathannavar** — [@mukund0715-collab](https://github.com/mukund0715-collab)
