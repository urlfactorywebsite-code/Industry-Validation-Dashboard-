import json
from openai import AsyncOpenAI

SYSTEM_PROMPT = """Classify a company using only the supplied website evidence and the user's target industries/services.
Identify the company's primary industry and core products or services from the website evidence.
Match on meaning, not exact wording: synonyms, paraphrases, and closely related offerings count (for example, "customer relationship management platform" matches "CRM").
Only set match=true when the company's core business, primary industry, or main offerings align with one or more target_industries_and_services (do not match solely on incidental mentions of client verticals or generic buzzwords).
Never infer or classify an industry from the domain name alone.
Return strict JSON with:
- company_name (string or null)
- industry (string or null)
- match (true, false, or null)
- matched_keywords (array of strings: ONLY copy exact keyword strings from target_industries_and_services that are supported by the website evidence; return [] if match is false or null)
- reason (short string explaining the decision for every result)
- confidence (number from 0 to 1)
Always provide a clear reason for every decision. If website evidence is insufficient, unavailable, or ambiguous, set match=null and industry=null and explain why."""


async def classify_company(
    client: AsyncOpenAI,
    model: str,
    domain: str,
    website: dict,
    keywords: list[str],
) -> dict:
    if not website.get("text") or not str(website.get("text")).strip():
        return {
            "company_name": None,
            "industry": None,
            "match": None,
            "matched_keywords": [],
            "reason": "No usable company website information was found; manual review is required.",
            "confidence": 0.0,
        }

    prompt = {
        "domain": domain,
        "website_url": website.get("url"),
        "website_evidence": website["text"],
        "target_industries_and_services": keywords,
    }
    response = await client.chat.completions.create(
        model=model,
        temperature=0,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(prompt)},
        ],
    )
    data = json.loads(response.choices[0].message.content or "{}")
    try:
        confidence = max(0.0, min(1.0, float(data.get("confidence", 0))))
    except (TypeError, ValueError):
        confidence = 0.0
    match = data.get("match") if data.get("match") in (True, False, None) else None
    raw_matched = data.get("matched_keywords") or []
    if not isinstance(raw_matched, list):
        raw_matched = [str(raw_matched)]

    keyword_lookup = {k.strip().lower(): k for k in keywords if k and k.strip()}
    if match is True:
        canonical_matches: list[str] = []
        seen_lower: set[str] = set()
        for item in raw_matched:
            key = str(item).strip().lower()
            if key in keyword_lookup and key not in seen_lower:
                seen_lower.add(key)
                canonical_matches.append(keyword_lookup[key])
        matched_keywords = canonical_matches or [
            str(k).strip() for k in raw_matched if str(k).strip()
        ]
    else:
        matched_keywords = []

    return {
        "company_name": data.get("company_name"),
        "industry": data.get("industry"),
        "match": match,
        "matched_keywords": matched_keywords,
        "reason": str(data.get("reason") or "No explanation returned")[:1500],
        "confidence": confidence,
    }
