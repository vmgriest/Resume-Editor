#!/usr/bin/env python3
"""
Resume Builder — Google Docs Edition.

Free stack:
  - Groq API  (free at console.groq.com — no credit card)
  - Google Docs API  (writes a properly formatted, shareable document)

First-time setup:
  1. Groq API key (free):
       https://console.groq.com → API Keys → Create API Key
       set GROQ_API_KEY=gsk_...

  2. Google Docs API credentials:
       python resume_builder.py --setup

  3. Fill in your profile:
       data/profile.json

Usage:
  python resume_builder.py                          interactive job description
  python resume_builder.py --job-file job.txt       load from file
  python resume_builder.py --job-text "..."         inline text
  python resume_builder.py --doc-id 1BxiMVs0...    update an existing doc
  python resume_builder.py --fill-gaps              include ALL job requirements, even missing ones
"""

import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

try:
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    from groq import Groq
    from groq import RateLimitError as GroqRateLimitError
    import openai
    from json_repair import repair_json
except ImportError as e:
    print(f"[error] Missing dependency: {e}")
    print("Run: pip install -r requirements.txt")
    sys.exit(1)

PROFILE_PATH  = Path("data/profile.json")
TOKEN_PATH    = Path("token.json")
CREDS_PATH    = Path("credentials.json")
SCOPES        = [
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/drive.metadata",
]
GROQ_MODEL    = "llama-3.3-70b-versatile"


# ---------------------------------------------------------------------------
# Gemini — AI resume tailoring
# ---------------------------------------------------------------------------

_RESUME_SCHEMA = """\
{{
  "target_company": "string (the company being applied to)",
  "summary": "string",
  "experience": [
    {{
      "title": "string",
      "company": "string",
      "dates": "string",
      "location": "string",
      "bullets": ["string"]
    }}
  ],
  "education": [
    {{
      "degree": "string",
      "institution": "string",
      "location": "string",
      "date": "string",
      "gpa": "string",
      "honors": "string"
    }}
  ],
  "projects": [
    {{
      "name": "string",
      "description": "string",
      "technologies": "string"
    }}
  ],
  "skills": {{
    "Category": "skill1, skill2, skill3"
  }}
}}"""

GROQ_PROMPT = """\
You are an expert resume writer. Given a candidate's complete profile and a job \
description, create a tailored one-page resume. Use ONLY information from the profile — \
never fabricate or embellish anything.

DETAIL & LENGTH RULES:
- No summary section — jump straight into education then experience.
- Work experience: include ALL jobs. Allocate bullets by relevance: give the most \
  relevant job 4-5 detailed bullets, secondary jobs 2-3, least relevant 1-2. \
  Each bullet starts with an action verb and includes specific details, technologies, \
  and outcomes from the profile — do not truncate or genericize real accomplishments.
- Projects: Select the 4-5 projects that BEST match the specific job requirements. \
  First identify the key technical skills, tools, and domains in the job description. \
  Then score EVERY project in the profile against those requirements — consider \
  technology overlap, domain similarity, and complexity. Pick the highest-scoring \
  projects, not just the first ones listed. Different jobs should yield different \
  project selections. Each description is 2-3 sentences covering what it does, the \
  key technologies used, and one notable technical detail or outcome.
- Skills: 5-6 categories using items actually in the profile, tailored to the job.
- The resume should feel dense and substantive — every section should be rich with \
  real detail, not vague one-liners.

Return ONLY valid JSON — no markdown fences, no explanation — matching this schema:
""" + _RESUME_SCHEMA + """

CANDIDATE PROFILE:
{profile}

JOB DESCRIPTION:
{job}
"""

GROQ_PROMPT_FILL_GAPS = """\
You are an expert resume writer helping a candidate pass ATS screening for a \
specific role. You have the candidate's real profile AND the full job description.

TASK:
Create a tailored one-page resume. Cover key required qualifications — including \
gaps — by framing the candidate's closest real experience toward each requirement. \
Every bullet must sound authentic; no placeholder text.

DETAIL & LENGTH RULES:
- No summary section — jump straight into education then experience.
- Work experience: include ALL jobs. Allocate bullets by relevance: give the most \
  relevant job 4-5 detailed bullets, secondary jobs 2-3, least relevant 1-2. \
  Each bullet starts with an action verb with specific details. One bullet per job \
  may bridge a gap — frame the candidate's closest real skill toward the requirement.
- Projects: Select the 4-5 projects that BEST match the specific job requirements. \
  First identify the key technical skills, tools, and domains in the job description. \
  Then score EVERY project in the profile against those requirements — consider \
  technology overlap, domain similarity, and complexity. Pick the highest-scoring \
  projects, not just the first ones listed. Different jobs should yield different \
  project selections. Each description is 2-3 sentences covering what it does, the \
  key technologies, and one notable technical detail. Use job description terminology \
  where it accurately describes the project.
- Skills: 5-6 categories. Include the most important missing required skills from \
  the job description — prioritize, do NOT dump every skill listed in the posting.
- The resume should feel dense and substantive — every section rich with real detail.

Return ONLY valid JSON — no markdown fences, no explanation — matching this schema:
""" + _RESUME_SCHEMA + """

CANDIDATE PROFILE:
{profile}

JOB DESCRIPTION:
{job}
"""


def get_groq_client() -> Groq:
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        print("[error] GROQ_API_KEY is not set.")
        print("  Get a free key (no credit card): https://console.groq.com → API Keys")
        print('  Then run:  $env:GROQ_API_KEY="gsk_..."')
        sys.exit(1)
    return Groq(api_key=api_key)


OLLAMA_MODEL = "llama3:8b"
OLLAMA_BASE_URL = "http://localhost:11434/v1"


def _generate_with_ollama(prompt: str) -> str:
    client = openai.OpenAI(base_url=OLLAMA_BASE_URL, api_key="ollama")
    response = client.chat.completions.create(
        model=OLLAMA_MODEL,
        messages=[{"role": "user", "content": prompt}],
    )
    text = response.choices[0].message.content
    # Ollama may wrap the JSON in prose — extract just the JSON object
    start = text.find("{")
    end = text.rfind("}") + 1
    if start == -1 or end == 0:
        return text
    return text[start:end]


def generate_resume(client: Groq, profile: dict, job_description: str, fill_gaps: bool = False) -> dict:
    clean = {k: v for k, v in profile.items() if not k.startswith("_")}
    template = GROQ_PROMPT_FILL_GAPS if fill_gaps else GROQ_PROMPT
    prompt = template.format(
        profile=json.dumps(clean, indent=2),
        job=job_description,
    )

    mode = "fill-gaps" if fill_gaps else "standard"
    print(f"[model] Using Groq ({GROQ_MODEL}) — {mode} mode")
    try:
        response = client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
        )
        text = response.choices[0].message.content
        tokens = getattr(response.usage, "total_tokens", None)
        print(f"[model] Groq responded ({tokens} tokens)" if tokens else "[model] Groq responded")
    except GroqRateLimitError:
        print("[model] Groq rate limit hit — falling back to local Ollama (llama3:8b). Output quality may be lower.")
        text = _generate_with_ollama(prompt)

    try:
        resume_data = json.loads(text)
    except json.JSONDecodeError:
        print("JSON has minor issues, attempting auto-repair...")
        try:
            resume_data = json.loads(repair_json(text))
        except Exception as e:
            print(f"[error] Could not parse AI response: {e}")
            print("Response preview:", text[:400])
            sys.exit(1)

    # Safety trim — caps outliers without killing detail on the main job
    for exp in resume_data.get("experience", []):
        exp["bullets"] = exp.get("bullets", [])[:5]
    resume_data["projects"] = resume_data.get("projects", [])[:5]

    # Inject GitHub URLs from profile — Groq doesn't preserve them
    url_map = {p["name"].lower(): p.get("url", "") for p in profile.get("projects", [])}
    for proj in resume_data.get("projects", []):
        if not proj.get("url"):
            name = proj.get("name", "").lower()
            # Exact match first, then partial
            url = url_map.get(name, "")
            if not url:
                for pname, purl in url_map.items():
                    if name in pname or pname in name:
                        url = purl
                        break
            proj["url"] = url

    return resume_data


# ---------------------------------------------------------------------------
# Google Docs — authentication
# ---------------------------------------------------------------------------

def get_google_creds():
    if not CREDS_PATH.exists():
        print("[error] credentials.json not found.")
        print("Run:  python resume_builder.py --setup  for instructions.")
        sys.exit(1)

    creds = None
    if TOKEN_PATH.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(str(CREDS_PATH), SCOPES)
            creds = flow.run_local_server(port=0)
        TOKEN_PATH.write_text(creds.to_json())

    return creds


def get_docs_service(creds):
    return build("docs", "v1", credentials=creds)


def get_drive_service(creds):
    return build("drive", "v3", credentials=creds)


def rename_doc(drive_service, doc_id: str, title: str) -> None:
    drive_service.files().update(
        fileId=doc_id,
        body={"name": title},
    ).execute()


# ---------------------------------------------------------------------------
# Google Docs — document building
# ---------------------------------------------------------------------------

class Block:
    """One paragraph with formatting metadata."""
    def __init__(
        self,
        text: str,
        style: str = "NORMAL_TEXT",
        bold: bool = False,
        italic: bool = False,
        bullet: bool = False,
        right_text: str = "",    # appended as \t<text>, right-aligned via tab stop
        border_bottom: bool = False,
        bold_chars: int = 0,     # if > 0, only first N chars are bold (inline prefix)
        links: list = None,      # list of (start_offset, end_offset, url) for hyperlinks
    ):
        right_part = ("\t" + right_text) if right_text else ""
        self.text = text.rstrip("\n") + right_part + "\n"
        self.style = style
        self.bold = bold
        self.italic = italic
        self.bullet = bullet
        self.border_bottom = border_bottom
        self.bold_chars = bold_chars
        self.right_text = right_text
        self.links = links or []
        self.base_len = len(text.rstrip("\n"))  # length before the tab


_ACRONYMS = {
    "Ai", "Ml", "Api", "Apis", "Sql", "Nosql", "Css", "Html", "Http", "Https",
    "Url", "Urls", "Ui", "Ux", "Ci", "Cd", "Aws", "Gcp", "Sdk", "Ide",
    "Orm", "Mvc", "Mvvm", "Jwt", "Oauth", "Rest", "Grpc", "Llm", "Llms",
    "Nlp", "Cv", "Gpu", "Cpu", "Os", "Db", "Id", "Ids", "Cli", "Gui",
    "Json", "Xml", "Yaml", "Csv", "Pdf", "Ssms", "Ajax",
}
_MIXED_CASE = {
    "Devops": "DevOps",
}

def _fix_token(token: str) -> str:
    if token in _ACRONYMS:
        return token.upper()
    if token in _MIXED_CASE:
        return _MIXED_CASE[token]
    return token

def _fix_acronyms(text: str) -> str:
    """After title-casing, restore known acronyms to all-caps and fix mixed-case words."""
    words = text.split()
    fixed = []
    for w in words:
        # Handle slash-separated tokens like "Ai/Ml" or "Cloud/Devops"
        if "/" in w:
            parts = w.split("/")
            fixed.append("/".join(_fix_token(p) for p in parts))
        else:
            fixed.append(_fix_token(w))
    return " ".join(fixed)


def build_blocks(resume: dict, info: dict) -> list[Block]:
    """Turn the structured resume data into an ordered list of Blocks."""
    b: list[Block] = []

    # ── Header ──────────────────────────────────────────────────────────────
    b.append(Block(info.get("name", "Your Name"), style="HEADING_1"))

    contact_items = [
        (info.get("email", ""),     None),
        (info.get("phone", ""),     None),
        (info.get("location", ""),  None),
        ("LinkedIn",  info.get("linkedin", "") or None),
        ("Github",    info.get("github", "")   or None),
        ("Portfolio", info.get("portfolio", "") or None),
    ]
    contact_items = [(label, url) for label, url in contact_items if label]
    contact_line = ""
    links = []
    sep = "  |  "
    for i, (label, url) in enumerate(contact_items):
        if i > 0:
            contact_line += sep
        start = len(contact_line)
        contact_line += label
        end = len(contact_line)
        if url:
            links.append((start, end, url))
    if contact_line:
        b.append(Block(contact_line, links=links))

    # ── Education ───────────────────────────────────────────────────────────
    if resume.get("education"):
        b.append(Block(""))
        b.append(Block("Education", style="HEADING_2", border_bottom=True))
        for edu in resume["education"]:
            inst = edu.get("institution", "")
            loc  = edu.get("location", "")
            date = edu.get("date", "")
            inst_loc = f"{inst}, {loc}" if loc else inst
            header = f"{inst_loc}  —  {date}" if date else inst_loc
            b.append(Block(header, bold=True))
            deg    = edu.get("degree", "")
            honors = edu.get("honors", "")
            gpa    = edu.get("gpa", "")
            parts  = []
            if honors:
                deg = f"{deg} - {honors}"
            if gpa:
                parts.append(f"GPA {gpa}")
            detail = f"{deg}  —  {parts[0]}" if parts else deg
            b.append(Block(detail))

    # ── Work Experience ──────────────────────────────────────────────────────
    if resume.get("experience"):
        b.append(Block(""))
        b.append(Block("Work Experience", style="HEADING_2", border_bottom=True))
        for exp in resume["experience"]:
            title = exp.get("title", "")
            dates = exp.get("dates", "")
            title_dates = f"{title},  {dates}" if dates else title
            b.append(Block(title_dates, bold=True, italic=True))
            co  = exp.get("company", "")
            loc = exp.get("location", "")
            co_loc = f"{co}, {loc}" if loc else co
            b.append(Block(co_loc))
            for bullet in exp.get("bullets", []):
                b.append(Block(bullet[:1].upper() + bullet[1:] if bullet else "", bullet=True))

    # ── Projects ────────────────────────────────────────────────────────────
    if resume.get("projects"):
        b.append(Block(""))
        b.append(Block("Projects", style="HEADING_2", border_bottom=True))
        for proj in resume["projects"]:
            name = proj.get("name", "")
            desc = proj.get("description", "")
            url  = proj.get("url", "")
            text = f"{name}: {desc}" if desc else name
            links = [(0, len(name), url)] if url else []
            b.append(Block(text, bold_chars=len(name) + 1, links=links))

    # ── Technical Skills ────────────────────────────────────────────────────
    if resume.get("skills"):
        b.append(Block(""))
        b.append(Block("Technical Skills", style="HEADING_2", border_bottom=True))
        for category, items in resume["skills"].items():
            category = _fix_acronyms(category.title())
            line = f"{category}: {items}"
            b.append(Block(line, bold_chars=len(category) + 1))  # bold "Category:"

    return b


_FONT_PT = {
    "HEADING_1": 16,
    "HEADING_2": 11,
    "NORMAL_TEXT": 10,
}

# Content width: 8.5in page - 0.4in margins each side = 7.7in = 554pt
_CONTENT_WIDTH_PT = 554


def blocks_to_requests(blocks: list[Block]) -> list[dict]:
    """
    Convert blocks into a Google Docs batchUpdate request list.

    Order matters:
      1. insertText
      2. paragraph styles (named style, spacing, tab stops, border)
      3. text styles (font size, bold, italic)
      4. bullet lists (must come last)
      5. document style (margins)
    """
    # ── 1. insertText ────────────────────────────────────────────────────────
    full_text = "".join(blk.text for blk in blocks)
    insert_requests = [
        {"insertText": {"location": {"index": 1}, "text": full_text}}
    ]

    # ── 2-4. Walk blocks, collect formatting ─────────────────────────────────
    para_requests: list[dict] = []
    text_requests: list[dict] = []
    bullet_requests: list[dict] = []

    pos = 1
    for blk in blocks:
        n = len(blk.text)
        end = pos + n

        # Named heading style
        if blk.style != "NORMAL_TEXT":
            para_requests.append({
                "updateParagraphStyle": {
                    "range": {"startIndex": pos, "endIndex": end},
                    "paragraphStyle": {"namedStyleType": blk.style},
                    "fields": "namedStyleType",
                }
            })

        # Tight spacing on every block
        space_below = 3 if blk.border_bottom else 1
        para_requests.append({
            "updateParagraphStyle": {
                "range": {"startIndex": pos, "endIndex": end},
                "paragraphStyle": {
                    "spaceAbove": {"magnitude": 0, "unit": "PT"},
                    "spaceBelow": {"magnitude": space_below, "unit": "PT"},
                    "lineSpacing": 100,
                },
                "fields": "spaceAbove,spaceBelow,lineSpacing",
            }
        })

        # Border below section headings
        if blk.border_bottom:
            para_requests.append({
                "updateParagraphStyle": {
                    "range": {"startIndex": pos, "endIndex": end},
                    "paragraphStyle": {
                        "borderBottom": {
                            "color": {"color": {"rgbColor": {
                                "red": 0.0, "green": 0.0, "blue": 0.0
                            }}},
                            "width": {"magnitude": 0.5, "unit": "PT"},
                            "padding": {"magnitude": 1, "unit": "PT"},
                            "dashStyle": "SOLID",
                        }
                    },
                    "fields": "borderBottom",
                }
            })

        # Font family + size (whole block except trailing \n)
        if n > 1:
            pt = _FONT_PT.get(blk.style, 10)
            text_requests.append({
                "updateTextStyle": {
                    "range": {"startIndex": pos, "endIndex": end - 1},
                    "textStyle": {
                        "fontSize": {"magnitude": pt, "unit": "PT"},
                        "weightedFontFamily": {"fontFamily": "Calibri", "weight": 400},
                    },
                    "fields": "fontSize,weightedFontFamily",
                }
            })

        # Bold — entire block or prefix only
        if blk.bold_chars > 0:
            text_requests.append({
                "updateTextStyle": {
                    "range": {"startIndex": pos, "endIndex": pos + blk.bold_chars},
                    "textStyle": {"bold": True},
                    "fields": "bold",
                }
            })
        elif blk.bold and n > 1:
            text_requests.append({
                "updateTextStyle": {
                    "range": {"startIndex": pos, "endIndex": end - 1},
                    "textStyle": {"bold": True},
                    "fields": "bold",
                }
            })

        # Italic
        if blk.italic and n > 1:
            text_requests.append({
                "updateTextStyle": {
                    "range": {"startIndex": pos, "endIndex": pos + blk.base_len},
                    "textStyle": {"italic": True},
                    "fields": "italic",
                }
            })

        # Hyperlinks
        for start_off, end_off, url in blk.links:
            text_requests.append({
                "updateTextStyle": {
                    "range": {
                        "startIndex": pos + start_off,
                        "endIndex": pos + end_off,
                    },
                    "textStyle": {"link": {"url": url}},
                    "fields": "link",
                }
            })

        if blk.bullet:
            bullet_requests.append({
                "createParagraphBullets": {
                    "range": {"startIndex": pos, "endIndex": end},
                    "bulletPreset": "BULLET_DISC_CIRCLE_SQUARE",
                }
            })

        pos = end

    # ── 5. Narrow margins (0.4 in = 29 pt) ───────────────────────────────────
    margin = {"magnitude": 29, "unit": "PT"}
    doc_style_requests = [
        {
            "updateDocumentStyle": {
                "documentStyle": {
                    "marginTop": margin,
                    "marginBottom": margin,
                    "marginLeft": margin,
                    "marginRight": margin,
                },
                "fields": "marginTop,marginBottom,marginLeft,marginRight",
            }
        }
    ]

    return insert_requests + para_requests + text_requests + bullet_requests + doc_style_requests


def clear_doc(service, doc_id: str) -> None:
    """Delete all body content from an existing Google Doc."""
    doc = service.documents().get(documentId=doc_id).execute()
    content = doc.get("body", {}).get("content", [])
    if not content:
        return
    end_index = content[-1].get("endIndex", 2) - 1
    if end_index <= 1:
        return
    service.documents().batchUpdate(
        documentId=doc_id,
        body={"requests": [
            {"deleteContentRange": {"range": {"startIndex": 1, "endIndex": end_index}}}
        ]},
    ).execute()


def write_to_doc(service, doc_id: str, resume: dict, info: dict) -> None:
    print("Clearing document...")
    clear_doc(service, doc_id)

    print("Building content...")
    blocks = build_blocks(resume, info)
    requests = blocks_to_requests(blocks)

    print(f"Applying {len(requests)} formatting operations...")
    # Send in batches of 200 to stay within API limits
    for i in range(0, len(requests), 200):
        service.documents().batchUpdate(
            documentId=doc_id,
            body={"requests": requests[i : i + 200]},
        ).execute()


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------

def load_profile(path: Path) -> dict:
    if not path.exists():
        print(f"[error] Profile not found: {path}")
        print("Run:  python resume_builder.py --init")
        sys.exit(1)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def get_job_description(args: argparse.Namespace) -> str:
    if args.job_file:
        p = Path(args.job_file)
        if not p.exists():
            print(f"[error] File not found: {args.job_file}")
            sys.exit(1)
        return p.read_text(encoding="utf-8").strip()

    if args.job_text:
        return args.job_text.strip()

    print("Paste the job description, then press Enter and Ctrl+D (Mac/Linux) or Ctrl+Z+Enter (Windows):\n")
    try:
        text = sys.stdin.read().strip()
    except KeyboardInterrupt:
        print("\nCancelled.")
        sys.exit(0)
    if not text:
        print("[error] No job description provided.")
        sys.exit(1)
    return text


def print_setup_instructions() -> None:
    print("""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 STEP 1 — Free Groq API key (no credit card needed)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  1. Go to:  https://console.groq.com
  2. Sign up / log in → click "API Keys" → "Create API Key"
  3. Copy the key (starts with gsk_...)
  4. Set the environment variable:
       PowerShell: $env:GROQ_API_KEY="gsk_..."
       Mac/Linux:  export GROQ_API_KEY=gsk_...

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 STEP 2 — Google Docs API credentials (one-time)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  1. Go to:  https://console.cloud.google.com
  2. Create a new project (top-left dropdown → New Project)
  3. Enable the Google Docs API:
       APIs & Services → Enable APIs & Services
       Search "Google Docs API" → Enable
  4. Create OAuth credentials:
       APIs & Services → Credentials
       → Create Credentials → OAuth client ID
       → Application type: Desktop app → Create
       → Download JSON
  5. Rename the downloaded file to:  credentials.json
     Move it to this folder:
""" + f"       {Path.cwd()}" + """

  The first time you run the script, a browser window will open
  asking you to log in to Google and allow access.
  After that, authentication is saved automatically to token.json.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 Then run:
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  python resume_builder.py --job-file job_posting.txt
""")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Resume Builder — Google Docs edition (free, uses Gemini AI)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  python resume_builder.py --setup                  show setup instructions
  python resume_builder.py                          paste job description interactively
  python resume_builder.py --job-file job.txt       load job description from file
  python resume_builder.py --job-text "..."         inline job description
  python resume_builder.py --doc-id 1BxiMVs0...    update an existing Google Doc
        """,
    )
    parser.add_argument("--setup", action="store_true",
                        help="Show setup instructions for Gemini and Google Docs API")
    parser.add_argument("--job-file", metavar="FILE",
                        help="Path to a file containing the job description")
    parser.add_argument("--job-text", metavar="TEXT",
                        help="Job description as a string argument")
    parser.add_argument("--doc-id", metavar="ID",
                        help="Google Doc ID to update instead of creating a new one")
    parser.add_argument("--profile", metavar="FILE", default=str(PROFILE_PATH),
                        help=f"Path to profile JSON (default: {PROFILE_PATH})")
    parser.add_argument("--fill-gaps", action="store_true",
                        help="Include ALL job requirements on the resume, even ones not in your profile")

    args = parser.parse_args()

    if args.setup:
        print_setup_instructions()
        return

    profile = load_profile(Path(args.profile))
    info = profile.get("personal_info", {})
    job_description = get_job_description(args)

    # Generate tailored content with Groq
    groq_client = get_groq_client()
    resume_data = generate_resume(groq_client, profile, job_description, fill_gaps=args.fill_gaps)

    # Write to Google Doc
    creds = get_google_creds()
    service = get_docs_service(creds)
    drive_service = get_drive_service(creds)

    name = info.get("name", "Resume")
    company = resume_data.get("target_company", "Resume")
    title = f"{name} — {company}"

    if args.doc_id:
        doc_id = args.doc_id
        print(f"\nUpdating existing doc...")
        print(f"Renaming doc to: {title}")
        rename_doc(drive_service, doc_id, title)
    else:
        doc = service.documents().create(body={"title": title}).execute()
        doc_id = doc["documentId"]
        print(f"\nCreated new Google Doc: {title}")

    write_to_doc(service, doc_id, resume_data, info)

    url = f"https://docs.google.com/document/d/{doc_id}/edit"
    print(f"\nDone! Open your resume:")
    print(f"  {url}")


if __name__ == "__main__":
    main()
