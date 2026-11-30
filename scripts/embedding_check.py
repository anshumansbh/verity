"""Quick retrieval check for choosing the local embedding model (ADR-0015).

Two small hand-labelled tasks that mirror Verity's uses:
  1. job relevance: rank job snippets against a generic Android Automotive profile
     (pre-filter before any paid model call) — reported as pairwise ranking accuracy
     (AUC) and the precision of the top 8;
  2. memory lookup: match a question to the stored fact that answers it (top-1 accuracy).
Also reports load time, embedding latency and process memory growth.

Usage: uv run python scripts/embedding_check.py [model ...]
"""

import resource
import sys
import time

import numpy as np
from fastembed import TextEmbedding

PROFILE = (
    "Android developer with 4 years of experience building Android Automotive OS (AAOS) "
    "apps and system services: Kotlin, Java, Jetpack, car app library, vehicle HAL basics, "
    "AOSP builds, infotainment and IVI. Looking for senior Android or automotive "
    "infotainment roles in India or remote."
)

RELEVANT = [
    "Senior Android Engineer, Android Automotive OS: build IVI apps with Kotlin and the Car API.",
    "Infotainment Software Engineer — AAOS, Android framework services, CarService, Bengaluru.",
    "Android Developer (Automotive) 3-6 years: Jetpack Compose, Kotlin, in-vehicle apps.",
    "Software Engineer, In-Vehicle Infotainment: Android Automotive, VHAL integration, Java.",
    "Senior Kotlin developer for our connected car Android app and head-unit platform.",
    "AAOS Application Developer: media, navigation and HVAC apps for production vehicles.",
    "Android Platform Engineer (Automotive): AOSP customisation, system services, Hyderabad.",
    "Lead Android Engineer, digital cockpit: Android Automotive, Car App Library, MVVM.",
    "Embedded Android developer for automotive head units; Kotlin/Java, Binder, AIDL.",
    "Remote (India) — Android Automotive engineer for EV charging and vehicle apps.",
]
IRRELEVANT = [
    "Senior iOS Engineer: Swift, SwiftUI, UIKit, App Store releases.",
    "Data Scientist: Python, pandas, ML models for credit risk.",
    "Frontend Engineer: React, TypeScript, Next.js design systems.",
    "Mechanical Design Engineer for automotive chassis components, CATIA.",
    "AUTOSAR Classic BSW engineer: C, MCAL, CAN stack configuration.",
    "Sales Manager, automotive dealerships, North India region.",
    "DevOps Engineer: Kubernetes, Terraform, AWS cost optimisation.",
    "Android Intern (6 months), fresh graduates welcome.",
    "QA Analyst for banking web applications, Selenium.",
    "Principal AOSP Kernel Engineer, 12+ years Linux kernel and BSP bring-up required.",
]

MEMORY = [
    ("Where do I live?", "The user lives in India and prefers roles there or remote."),
    ("When should the job report arrive?", "Send the daily job digest at 08:00 IST."),
    ("Which email gets the job digest?", "Job reports go to the user's Outlook address."),
    ("What's my monthly AI budget?", "Keep model spending around 3 to 6 dollars a month."),
    (
        "Do I want jobs needing deep AOSP experience?",
        "Avoid roles that require extensive AOSP platform experience.",
    ),
    ("What phone app do I use Verity from?", "The user talks to Verity from an Android app."),
    ("Which cloud hosts Verity?", "Verity runs on a Hostinger VPS with 4 GB of RAM."),
    ("How many years have I worked?", "The user has about four years of professional experience."),
    ("Which language model do we use?", "Verity uses Anthropic Claude through the API."),
    ("Should the email be approved first?", "The daily email may be sent without approval."),
]

DEFAULT_MODELS = [
    "BAAI/bge-small-en-v1.5",
    "snowflake/snowflake-arctic-embed-s",
    "jinaai/jina-embeddings-v2-small-en",
    "BAAI/bge-base-en-v1.5",
]


def rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def unit(vectors: list[np.ndarray]) -> np.ndarray:
    m = np.array(vectors)
    return m / np.linalg.norm(m, axis=1, keepdims=True)


def check(name: str) -> None:
    before = rss_mb()
    t0 = time.perf_counter()
    model = TextEmbedding(model_name=name, cache_dir="data/models", threads=2)
    load_s = time.perf_counter() - t0

    jobs = RELEVANT + IRRELEVANT
    t0 = time.perf_counter()
    docs = unit(list(model.passage_embed(jobs)))
    embed_ms = (time.perf_counter() - t0) * 1000 / len(jobs)
    query = unit(list(model.query_embed([PROFILE])))[0]
    scores = docs @ query
    rel, irr = scores[: len(RELEVANT)], scores[len(RELEVANT) :]
    auc = float(np.mean([r > i for r in rel for i in irr]))
    top = np.argsort(-scores)[:8]
    p_at_8 = float(np.mean([i < len(RELEVANT) for i in top]))

    facts = unit(list(model.passage_embed([f for _, f in MEMORY])))
    questions = unit(list(model.query_embed([q for q, _ in MEMORY])))
    top1 = float(np.mean(np.argmax(questions @ facts.T, axis=1) == np.arange(len(MEMORY))))

    print(
        f"{name:<38} auc={auc:.2f} p@8={p_at_8:.2f} memory@1={top1:.2f} "
        f"margin={rel.mean() - irr.mean():.3f} load={load_s:.1f}s "
        f"embed={embed_ms:.1f}ms/doc rss+={rss_mb() - before:.0f}MB"
    )


if __name__ == "__main__":
    for model_name in sys.argv[1:] or DEFAULT_MODELS:
        check(model_name)
