#!/usr/bin/env python3
"""
Sync GitHub repos → profile.json projects.

Usage:
  python sync_github_projects.py              # reads token from github_token.json
  python sync_github_projects.py --dry-run    # preview without writing

Token file: github_token.json  →  {"token": "github_pat_..."}
"""

import argparse
import json
import os
import sys
import urllib.request
import urllib.error

GITHUB_USER = "vmgriest"
PROFILE_PATH = os.path.join(os.path.dirname(__file__), "data", "profile.json")
GITHUB_TOKEN_PATH = os.path.join(os.path.dirname(__file__), "github_token.json")

# GitHub language name → display label
LANGUAGE_MAP = {
    "C#": "C#", "Python": "Python", "JavaScript": "JavaScript",
    "TypeScript": "TypeScript", "Java": "Java", "PHP": "PHP",
    "HTML": "HTML", "CSS": "CSS", "Go": "Go", "Rust": "Rust",
    "C": "C", "C++": "C++", "R": "R", "Shell": "Shell",
    "Jupyter Notebook": "Python", "Dockerfile": "Docker",
}

# Root filenames/patterns → technology label
FILE_TECH_MAP = {
    "Dockerfile": "Docker",
    "docker-compose.yml": "Docker Compose",
    "docker-compose.yaml": "Docker Compose",
    ".dockerignore": "Docker",
    "swagger.yml": "Swagger",
    "swagger.yaml": "Swagger",
    "openapi.yml": "Swagger",
    "openapi.yaml": "Swagger",
    "swagger.json": "Swagger",
    "openapi.json": "Swagger",
    "redis.conf": "Redis",
    "celery.py": "Celery",
    "Makefile": "Make",
    "terraform.tf": "Terraform",
    ".github": "GitHub Actions",
}

# requirements.txt / package.json package name fragments → technology label
PACKAGE_TECH_MAP = {
    "redis": "Redis",
    "celery": "Celery",
    "sqlalchemy": "SQLAlchemy",
    "flask": "Flask",
    "fastapi": "FastAPI",
    "django": "Django",
    "pytest": "pytest",
    "docker": "Docker",
    "swagger": "Swagger",
    "flasgger": "Swagger",
    "apispec": "Swagger",
    "torch": "PyTorch",
    "tensorflow": "TensorFlow",
    "sklearn": "scikit-learn",
    "scikit-learn": "scikit-learn",
    "pandas": "Pandas",
    "numpy": "NumPy",
    "opencv": "OpenCV",
    "express": "Express",
    "react": "React",
    "vue": "Vue",
    "next": "Next.js",
    "prisma": "Prisma",
    "mongoose": "MongoDB",
    "pymongo": "MongoDB",
    "psycopg": "PostgreSQL",
    "asyncpg": "PostgreSQL",
    "mysql": "MySQL",
    "jwt": "JWT",
    "authlib": "OAuth",
    "dotenv": ".env",
    "ollama": "Ollama",
}


def github_get(path: str, token: str | None) -> dict | list:
    url = f"https://api.github.com{path}"
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "sync-github-projects",
    })
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read())


def safe_get(path: str, token: str | None) -> dict | list | None:
    try:
        return github_get(path, token)
    except urllib.error.HTTPError:
        return None


def fetch_repos(token: str | None) -> list[dict]:
    repos, page = [], 1
    while True:
        batch = github_get(f"/users/{GITHUB_USER}/repos?per_page=100&page={page}&sort=updated", token)
        if not batch:
            break
        repos.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return [r for r in repos if not r.get("fork")]


def detect_technologies(repo: dict, token: str | None) -> list[str]:
    techs = set()
    name = repo["name"]

    # 1. All languages used in the repo
    langs = safe_get(f"/repos/{GITHUB_USER}/{name}/languages", token) or {}
    for lang in langs:
        label = LANGUAGE_MAP.get(lang, lang)
        if label:
            techs.add(label)

    # 2. Repo topics (user-tagged)
    for topic in repo.get("topics", []):
        # normalize topic slug → title
        label = topic.replace("-", " ").title()
        # map well-known slugs
        known = {
            "docker": "Docker", "redis": "Redis", "flask": "Flask",
            "fastapi": "FastAPI", "django": "Django", "pytorch": "PyTorch",
            "tensorflow": "TensorFlow", "react": "React", "vue": "Vue",
            "swagger": "Swagger", "openapi": "Swagger", "celery": "Celery",
            "postgresql": "PostgreSQL", "mysql": "MySQL", "mongodb": "MongoDB",
            "rest-api": "REST API", "machine-learning": "Machine Learning",
            "deep-learning": "Deep Learning", "nlp": "NLP",
            "computer-vision": "Computer Vision", "ollama": "Ollama",
            "scikit-learn": "scikit-learn", "pandas": "Pandas",
        }
        techs.add(known.get(topic, label))

    # 3. Root-level file scan
    contents = safe_get(f"/repos/{GITHUB_USER}/{name}/contents", token)
    root_files = {item["name"] for item in (contents or []) if item.get("type") in ("file", "dir")}

    for fname, tech in FILE_TECH_MAP.items():
        if fname in root_files:
            techs.add(tech)

    # Check .github/workflows directory → GitHub Actions
    if ".github" in root_files:
        workflows = safe_get(f"/repos/{GITHUB_USER}/{name}/contents/.github/workflows", token)
        if workflows:
            techs.add("GitHub Actions")

    # 4. Parse requirements.txt for Python deps
    if "requirements.txt" in root_files:
        req_file = safe_get(f"/repos/{GITHUB_USER}/{name}/contents/requirements.txt", token)
        if req_file and req_file.get("encoding") == "base64":
            import base64
            content = base64.b64decode(req_file["content"]).decode("utf-8", errors="ignore").lower()
            for pkg, tech in PACKAGE_TECH_MAP.items():
                if pkg in content:
                    techs.add(tech)

    # 5. Parse package.json for Node deps
    if "package.json" in root_files:
        pkg_file = safe_get(f"/repos/{GITHUB_USER}/{name}/contents/package.json", token)
        if pkg_file and pkg_file.get("encoding") == "base64":
            import base64
            try:
                pkg_json = json.loads(base64.b64decode(pkg_file["content"]))
                all_deps = {**pkg_json.get("dependencies", {}), **pkg_json.get("devDependencies", {})}
                for dep in all_deps:
                    dep_lower = dep.lower()
                    for pkg, tech in PACKAGE_TECH_MAP.items():
                        if pkg in dep_lower:
                            techs.add(tech)
            except (json.JSONDecodeError, Exception):
                pass

    return sorted(techs)


def repo_to_project(repo: dict, token: str | None) -> dict:
    print(f"    Scanning {repo['name']}...", end=" ", flush=True)
    techs = detect_technologies(repo, token)
    print(f"{len(techs)} techs found")
    return {
        "name": repo["name"],
        "description": repo.get("description") or f"GitHub project: {repo['name']}.",
        "technologies": techs,
        "url": repo["html_url"],
        "highlights": [],
        "role": "Solo",
    }


def normalize_url(url: str) -> str:
    return url.rstrip("/").lower()


def main():
    parser = argparse.ArgumentParser(description="Sync GitHub repos into profile.json projects.")
    parser.add_argument("--dry-run", action="store_true", help="Print changes without writing")
    parser.add_argument("--update-techs", action="store_true", help="Re-scan and update technologies for existing projects too")
    args = parser.parse_args()

    token = os.environ.get("GITHUB_TOKEN")
    if not token and os.path.exists(GITHUB_TOKEN_PATH):
        with open(GITHUB_TOKEN_PATH, encoding="utf-8") as f:
            token = json.load(f).get("token")
    if not token:
        print("Tip: add a GitHub token to github_token.json to avoid rate limits.")

    print(f"Fetching repos for {GITHUB_USER}...")
    try:
        repos = fetch_repos(token)
    except Exception as e:
        print(f"Error fetching repos: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Found {len(repos)} non-fork repos.")

    with open(PROFILE_PATH, encoding="utf-8") as f:
        profile = json.load(f)

    repo_by_url = {normalize_url(r["html_url"]): r for r in repos}
    existing_urls = {normalize_url(p["url"]) for p in profile["projects"] if p.get("url")}
    new_repos = [r for r in repos if normalize_url(r["html_url"]) not in existing_urls]

    # --- Update technologies on existing projects ---
    if args.update_techs:
        print(f"\nRe-scanning technologies for existing projects:")
        updated = 0
        for project in profile["projects"]:
            repo = repo_by_url.get(normalize_url(project.get("url", "")))
            if not repo:
                continue
            new_techs = detect_technologies(repo, token)
            if new_techs != project.get("technologies"):
                print(f"  ~ {project['name']}")
                print(f"    before: {project['technologies']}")
                print(f"    after:  {new_techs}")
                if not args.dry_run:
                    project["technologies"] = new_techs
                updated += 1
        if updated == 0:
            print("  No technology changes detected.")

    # --- Add new repos ---
    if new_repos:
        print(f"\nScanning {len(new_repos)} new repo(s):")
        new_projects = [repo_to_project(r, token) for r in new_repos]
        print(f"\n{'DRY RUN — ' if args.dry_run else ''}Projects to add:")
        for p in new_projects:
            print(f"  + {p['name']}")
            print(f"    description:  {p['description']}")
            print(f"    technologies: {p['technologies']}")
        if not args.dry_run:
            profile["projects"].extend(new_projects)
    else:
        new_projects = []
        if not args.update_techs:
            print("profile.json is already up to date — no new repos found.")
            print("Tip: run with --update-techs to refresh technologies on existing projects.")
            return

    if args.dry_run:
        print("\nDry run — profile.json not modified.")
        return

    with open(PROFILE_PATH, "w", encoding="utf-8") as f:
        json.dump(profile, f, indent=2, ensure_ascii=False)

    if new_projects:
        print(f"\nAdded {len(new_projects)} project(s) to {PROFILE_PATH}.")
    if args.update_techs:
        print(f"Updated technologies in {PROFILE_PATH}.")
    print("Review the entries and fill in highlights/descriptions as needed.")


if __name__ == "__main__":
    main()
