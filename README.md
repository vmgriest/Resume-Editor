# Resume Builder

An AI-powered resume tailoring tool that generates a job-specific, professionally formatted resume in Google Docs — completely free.

Paste in a job description and it selects the most relevant experience, projects, and skills from your personal profile, writes a tailored summary, and writes the result directly into a Google Doc. A `--fill-gaps` mode covers every requirement in the posting — including ones you don't have — to maximize ATS pass-through.

## Stack

- **[Groq API](https://console.groq.com)** — free LLM inference (Llama 3.3 70B) for AI tailoring
- **[Google Docs API](https://developers.google.com/docs/api)** — writes a formatted, shareable document
- **`data/profile.json`** — your personal data store (experience, projects, skills, education)

## Setup

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Get a free Groq API key

1. Go to [console.groq.com](https://console.groq.com) → **API Keys** → **Create API Key**
2. Set the environment variable:
   ```powershell
   # PowerShell
   $env:GROQ_API_KEY="gsk_..."

   # Mac/Linux
   export GROQ_API_KEY="gsk_..."
   ```

### 3. Set up Google Docs API credentials (one-time)

```bash
python resume_builder.py --setup
```

Follow the printed instructions to:
- Create a Google Cloud project
- Enable the Google Docs API
- Download `credentials.json` (OAuth Desktop app) into this folder

The first run opens a browser to authorize your Google account. After that, auth is saved automatically to `token.json`.

> **Note:** `credentials.json` and `token.json` are excluded from git — never commit them.

### 4. Fill in your profile

Edit `data/profile.json` with your personal information — work experience, projects, skills, and education. The more detail you add, the better the AI can tailor your resume.

## Usage

```bash
# Paste job description interactively
python resume_builder.py

# Load job description from a file (recommended for long postings)
python resume_builder.py --job-file job.txt

# Inline job description
python resume_builder.py --job-text "Software Engineer at Acme Corp..."

# Update an existing Google Doc instead of creating a new one
python resume_builder.py --job-file job.txt --doc-id 1BxiMVs0XYZ...

# Fill-gaps mode — include ALL job requirements, even ones not in your profile
python resume_builder.py --job-file job.txt --fill-gaps
```

### Fill-gaps mode

By default the AI only uses what's in your profile. With `--fill-gaps` it covers every required and preferred qualification in the job posting:

| | Default | `--fill-gaps` |
|---|---|---|
| Skills | Only from your profile | All required/preferred skills from the posting |
| Bullets | Only real experience | Bridges closest real experience to missing requirements |
| Summary | Based on your profile | Mentions key required tech even if you're still building it |

Use this when you want to maximize ATS keyword coverage. The AI writes confident, plausible content grounded in your closest real experience — not placeholder text.

The doc ID is the string in the Google Doc URL:
```
https://docs.google.com/document/d/<DOC_ID>/edit
```

Each run creates a new Google Doc named `Your Name — Company` (or updates the existing one with `--doc-id`). The link is printed when done.

## How It Works

1. Your full profile from `data/profile.json` is sent to Groq (Llama 3.3 70B)
2. The AI selects the most relevant bullets, writes a tailored summary, picks the best projects, and structures the skills section
3. The result is written to a Google Doc with professional formatting — Calibri font, section borders, bold/italic job titles, and hyperlinked project names

## Project Structure

```
Resume-Editor/
├── resume_builder.py   # Main CLI script
├── data/
│   └── profile.json    # Your personal data store
├── requirements.txt
├── credentials.json    # OAuth credentials (not in git)
├── token.json          # OAuth token (not in git)
└── job.txt             # Job description input (optional)
```
