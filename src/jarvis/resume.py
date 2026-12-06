# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from .models import Job

BASE_RESUME = """RAMESH ARAVIND — Senior SDET | Automation Engineer | CI/CD Quality
Summary: Senior SDET with 7+ years building end-to-end test automation and CI/CD quality platforms.
Skills: Playwright, Cypress, Selenium WebDriver, Vitest, TypeScript, Python, Java, SQL, REST Assured, Postman, OpenAPI, Contract Testing, k6, GitHub Actions, Jenkins, Docker, Kubernetes, AWS EKS, Temporal, Datadog, Sentry, SOC 2, HIPAA.
Experience:
- Senior SDET, JoulestoWatts (Client: Hinge Health, Feb 2025 - Present): StreamGuard (34 checks, OpenCV, Whisper, FFmpeg, Temporal, AWS EKS); 4-layer 22-check CI/CD gates (200+ daily runs, <0.5% flake rate, 4 days -> <30 min, 33% faster CI); Playwright + Cypress (40% faster UI); NestJS, Fastify, Kafka, Prisma, k6, Datadog, Sentry; SOC 2/HIPAA; mentored 2-5 SDETs.
- SDET (Contract), Adobe India (Jan 2024 - Feb 2025): Selenium Admin Console, REST Assured & Postman (3 contract mismatches), Jenkins CI (30% manual QA cut), <48h defect closure.
- Automation Test Engineer, Tech Mahindra (Mar 2019 - Nov 2023): Selenium (Cucumber BDD, TestNG, JUnit, POM) across 10+ banking & e-commerce releases, REST API validation, JIRA lifecycle.
"""


@dataclass
class TailorResult:
    version: str
    tailored_text: str
    diff: str
    matched_keywords: list[str]
    honest: bool
    unverified_tokens: list[str]


def verify_honesty(base_text: str, candidate_text: str) -> tuple[bool, list[str]]:
    """Verify no new technical claims/skills were fabricated beyond the base resume."""
    base_words = set(re.findall(r"[A-Za-z][A-Za-z0-9_+#.-]{2,}", base_text.lower()))
    cand_words = set(re.findall(r"[A-Za-z][A-Za-z0-9_+#.-]{2,}", candidate_text.lower()))
    # Allowed connective words used in reordering headers
    allowed = {"prioritized", "for", "role", "highlighted", "skills", "target", "focus"}
    extra = sorted(w for w in (cand_words - base_words - allowed) if len(w) > 3)
    return len(extra) == 0, extra


def tailor_resume(job: Job, base_text: str = BASE_RESUME, version: str = "v3-tailored") -> TailorResult:
    """Reorder and emphasize existing verified skills for the JD; never invent new claims."""
    jd_low = f"{job.title} {job.description}".lower()
    skills_line = ""
    for line in base_text.splitlines():
        if line.startswith("Skills:"):
            skills_line = line
            break

    skills = [s.strip() for s in skills_line.removeprefix("Skills:").rstrip(".").split(",") if s.strip()]
    matched = [s for s in skills if s.lower() in jd_low]
    rest = [s for s in skills if s not in matched]
    reordered = "Skills: " + ", ".join(matched + rest) + "."

    tailored = base_text.replace(skills_line, reordered) if skills_line else base_text
    diff = "\n".join(difflib.unified_diff(base_text.splitlines(), tailored.splitlines(), fromfile="base", tofile=version, lineterm=""))
    honest, unverified = verify_honesty(base_text, tailored)
    return TailorResult(version=version, tailored_text=tailored, diff=diff, matched_keywords=matched, honest=honest, unverified_tokens=unverified)
