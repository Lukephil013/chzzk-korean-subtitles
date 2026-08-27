"""Refresh the local League glossary from Riot Data Dragon plus curated Korean terms."""

from __future__ import annotations

import argparse
import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


VERSIONS_URL = "https://ddragon.leagueoflegends.com/api/versions.json"
DATA_URL = "https://ddragon.leagueoflegends.com/cdn/{version}/data/{locale}/{kind}.json"


# These are stable Korean League concepts, not guessed speech-recognition mistakes.
# New ASR aliases continue to be learned separately by the running companion.
CURATED_TERMS: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("탑", "role", "top lane or top laner", ()),
    ("정글", "role", "jungle role", ("정 글",)),
    ("미드", "role", "mid lane or mid laner", ("미 드",)),
    ("원딜", "role", "bottom-lane attack-damage carry", ("원 딜",)),
    ("서폿", "role", "support role", ("서 폿", "서포터")),
    ("바텀", "role", "bottom lane", ("봇",)),
    ("라이너", "role", "a lane player", ()),
    ("갱", "action", "gank", ()),
    ("갱킹", "action", "ganking a lane", ()),
    ("역갱", "action", "counter-gank", ()),
    ("카정", "action", "invading the enemy jungle", ()),
    ("로밍", "action", "leaving lane to pressure another area", ("로 밍",)),
    ("다이브", "action", "fighting an enemy under their turret", ()),
    ("백도어", "action", "attacking the enemy base away from the main fight", ("백 도어",)),
    ("스플릿", "action", "split pushing", ("스플릿 푸시",)),
    ("푸시", "lane", "pushing a minion wave", ()),
    ("프리징", "lane", "holding a minion wave in place", ()),
    ("라인전", "lane", "laning phase", ("라인 전",)),
    ("라인클리어", "lane", "clearing a minion wave", ("라인 클리어",)),
    ("딜교", "lane", "damage trade in lane", ("딜 교",)),
    ("주도권", "lane", "lane priority or initiative", ()),
    ("선푸시", "lane", "pushing the wave first", ("선 푸시",)),
    ("솔킬", "combat", "solo kill", ("솔로킬",)),
    ("킬각", "combat", "an opportunity to secure a kill", ("킬 각",)),
    ("한타", "combat", "team fight", ("한 타",)),
    ("이니시", "combat", "engage that starts a fight", ("이니쉬",)),
    ("포킹", "combat", "long-range chip damage", ("포 킹",)),
    ("카이팅", "combat", "attacking while maintaining distance", ("카이 팅",)),
    ("어그로", "combat", "enemy attention or target focus", ()),
    ("딜로스", "combat", "lost damage uptime", ("딜 로스",)),
    ("누킹", "combat", "very fast burst damage", ()),
    ("폭딜", "combat", "burst damage", ("폭 딜",)),
    ("지속딜", "combat", "sustained damage", ("지속 딜",)),
    ("CC", "combat", "crowd control", ("씨씨", "씨 씨")),
    ("점멸", "summoner_spell", "Flash", ("점 멸",)),
    ("텔포", "summoner_spell", "Teleport", ("텔레포트",)),
    ("강타", "summoner_spell", "Smite", ()),
    ("점화", "summoner_spell", "Ignite", ()),
    ("회복", "summoner_spell", "Heal", ()),
    ("정화", "summoner_spell", "Cleanse", ()),
    ("탈진", "summoner_spell", "Exhaust", ()),
    ("노플", "callout", "Flash is unavailable", ("노 플",)),
    ("노궁", "callout", "ultimate is unavailable", ("노 궁",)),
    ("노텔", "callout", "Teleport is unavailable", ("노 텔",)),
    ("궁", "ability", "ultimate ability", ()),
    ("패시브", "ability", "passive ability", ()),
    ("쿨", "ability", "ability cooldown", ("쿨타임", "쿨 타임")),
    ("스킬샷", "ability", "aimed skill shot", ("스킬 샷",)),
    ("바론", "objective", "Baron Nashor", ("바 론",)),
    ("용", "objective", "elemental dragon", ("드래곤",)),
    ("장로", "objective", "Elder Dragon", ("장로용", "장로 드래곤")),
    ("전령", "objective", "Rift Herald", ("협곡의 전령",)),
    ("공허 유충", "objective", "Void Grub", ("유충", "공허유충")),
    ("오브젝트", "objective", "neutral map objective", ("오브 젝트",)),
    ("포탑", "objective", "turret", ("타워",)),
    ("억제기", "objective", "inhibitor", ()),
    ("넥서스", "objective", "Nexus", ()),
    ("시야", "vision", "map vision", ()),
    ("와드", "vision", "ward", ()),
    ("제어 와드", "vision", "Control Ward", ("제어와드", "핑와")),
    ("부쉬", "map", "brush", ("수풀",)),
    ("강가", "map", "river area", ()),
    ("바위게", "jungle", "Rift Scuttler", ("게",)),
    ("두꺼비", "jungle", "Gromp", ()),
    ("칼날부리", "jungle", "Raptors jungle camp", ("칼부",)),
    ("돌거북", "jungle", "Krugs jungle camp", ()),
    ("블루", "jungle", "blue buff or Blue Sentinel", ()),
    ("레드", "jungle", "red buff or Red Brambleback", ()),
    ("정글링", "jungle", "clearing jungle camps", ()),
    ("리쉬", "jungle", "helping the jungler start a camp", ()),
    ("리콜", "macro", "recalling to base", ("귀환",)),
    ("합류", "macro", "joining teammates", ()),
    ("사이드", "macro", "side lane", ()),
    ("턴", "macro", "a team's timing window to act", ()),
    ("운영", "macro", "macro play and map management", ()),
    ("스노우볼", "macro", "turning a lead into a larger lead", ("스노우 볼",)),
    ("현상금", "economy", "champion or objective bounty", ()),
    ("제압골", "economy", "shutdown gold", ("제압 골드",)),
    ("CS", "economy", "minion or monster creep score", ("씨에스", "씨 에스")),
    ("렙", "economy", "level", ("레벨",)),
    ("성장", "economy", "champion scaling and accumulated resources", ()),
    ("코어템", "item", "completed core item", ("코어 템",)),
    ("템트리", "item", "item build path", ("템 트리",)),
    ("AD", "stat", "attack damage or physical-damage build", ("에이디",)),
    ("AP", "stat", "ability power or magic-damage build", ("에이피",)),
    ("공속", "stat", "attack speed", ()),
    ("방관", "stat", "armor penetration", ()),
    ("마관", "stat", "magic penetration", ()),
    ("흡혈", "stat", "life steal or healing from damage", ()),
    ("선픽", "draft", "early or blind pick", ("선 픽",)),
    ("후픽", "draft", "later counter-pick", ("후 픽",)),
    ("카운터픽", "draft", "counter-pick", ("카운터 픽",)),
    ("밴픽", "draft", "champion draft and bans", ("밴 픽",)),
    ("캐리", "slang", "carry the game", ()),
    ("버스", "slang", "being carried by teammates", ()),
    ("트롤", "slang", "intentionally or severely disruptive play", ()),
    ("던지다", "slang", "throw away a lead or game", ("던짐",)),
    ("말리다", "slang", "fall far behind", ("말림",)),
    ("피지컬", "slang", "mechanical skill", ()),
    ("뇌지컬", "slang", "game knowledge and decision-making", ()),
    ("미아", "callout", "lane opponent is missing", ("MIA",)),
)


def fetch_json(url: str) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "chzzk-local-subtitles/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def official_terms(
    version: str,
    champions_ko: dict[str, Any],
    champions_en: dict[str, Any],
    items_ko: dict[str, Any],
    items_en: dict[str, Any],
) -> list[dict[str, Any]]:
    terms: list[dict[str, Any]] = []
    english_champions = champions_en.get("data", {})
    for riot_key, champion in champions_ko.get("data", {}).items():
        canonical = str(champion.get("name", "")).strip()
        if not canonical:
            continue
        english_name = str(english_champions.get(riot_key, {}).get("name", riot_key)).strip()
        terms.append(
            {
                "canonical": canonical,
                "aliases": [],
                "source": "riot-ddragon",
                "category": "champion",
                "description": f"League champion ({english_name})",
                "english_name": english_name,
                "riot_ids": [str(champion.get("key", riot_key))],
                "patch": version,
                "uses": 0,
            }
        )

    english_items = items_en.get("data", {})
    merged_items: dict[str, dict[str, Any]] = {}
    for riot_id, item in items_ko.get("data", {}).items():
        if not item.get("gold", {}).get("purchasable"):
            continue
        if not item.get("maps", {}).get("11") or item.get("inStore") is False:
            continue
        canonical = str(item.get("name", "")).strip()
        if not canonical:
            continue
        english_name = str(english_items.get(riot_id, {}).get("name", "")).strip()
        record = merged_items.setdefault(
            canonical,
            {
                "canonical": canonical,
                "aliases": [],
                "source": "riot-ddragon",
                "category": "item",
                "description": f"Summoner's Rift item ({english_name})" if english_name else "Summoner's Rift item",
                "english_name": english_name,
                "riot_ids": [],
                "patch": version,
                "uses": 0,
            },
        )
        record["riot_ids"].append(str(riot_id))
    terms.extend(merged_items.values())
    return terms


def curated_terms() -> list[dict[str, Any]]:
    terms: list[dict[str, Any]] = []
    for canonical, category, description, related_names in CURATED_TERMS:
        # Only spacing variants are safe for unconditional local replacement.
        # Synonyms stay available to contextual retrieval without rewriting speech.
        canonical_without_spaces = canonical.replace(" ", "").casefold()
        safe_aliases = [
            name
            for name in related_names
            if name.replace(" ", "").casefold() == canonical_without_spaces
        ]
        terms.append(
            {
                "canonical": canonical,
                "aliases": safe_aliases,
                "related_names": list(related_names),
                "source": "curated",
                "category": category,
                "description": description,
                "uses": 0,
            }
        )
    return terms


def merge_terms(existing: dict[str, Any], incoming: list[dict[str, Any]], version: str) -> dict[str, Any]:
    terms = [dict(item) for item in existing.get("terms", []) if item.get("canonical")]
    by_canonical = {str(item["canonical"]): item for item in terms}
    for new_item in incoming:
        canonical = str(new_item["canonical"])
        old_item = by_canonical.get(canonical)
        if old_item is None:
            terms.append(new_item)
            by_canonical[canonical] = new_item
            continue

        old_aliases = list(old_item.get("aliases", []))
        for alias in new_item.get("aliases", []):
            if alias and alias != canonical and alias not in old_aliases:
                old_aliases.append(alias)
        old_item["aliases"] = old_aliases
        for key in ("category", "description", "english_name", "riot_ids", "patch", "related_names"):
            if key in new_item:
                old_item[key] = new_item[key]
        if old_item.get("source") != "learned":
            old_item["source"] = new_item.get("source", old_item.get("source", "seed"))
        old_item.setdefault("uses", 0)

    source_order = {"learned": 0, "curated": 1, "riot-ddragon": 2, "seed": 3}
    terms.sort(key=lambda item: (source_order.get(str(item.get("source")), 4), str(item.get("canonical"))))
    return {
        "version": 2,
        "context": "Korean League of Legends and gaming livestream speech",
        "catalog": {
            "provider": "Riot Data Dragon",
            "patch": version,
            "locale": "ko_KR",
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        },
        "terms": terms,
    }


def seed(glossary_path: Path, version: str | None = None) -> dict[str, Any]:
    versions = fetch_json(VERSIONS_URL)
    selected_version = version or str(versions[0])
    champions_ko = fetch_json(DATA_URL.format(version=selected_version, locale="ko_KR", kind="champion"))
    champions_en = fetch_json(DATA_URL.format(version=selected_version, locale="en_US", kind="champion"))
    items_ko = fetch_json(DATA_URL.format(version=selected_version, locale="ko_KR", kind="item"))
    items_en = fetch_json(DATA_URL.format(version=selected_version, locale="en_US", kind="item"))

    try:
        existing = json.loads(glossary_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        existing = {"version": 1, "terms": []}
    incoming = (
        official_terms(selected_version, champions_ko, champions_en, items_ko, items_en)
        + curated_terms()
    )
    catalog = merge_terms({"version": 1, "terms": []}, incoming, selected_version)
    catalog_path = glossary_path.with_name("league_catalog.json")
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    catalog_temporary = catalog_path.with_suffix(".tmp")
    catalog_temporary.write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    catalog_temporary.replace(catalog_path)

    merged = merge_terms(existing, incoming, selected_version)
    glossary_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = glossary_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(glossary_path)
    return merged


def main() -> None:
    parser = argparse.ArgumentParser(description="Refresh the local Korean League glossary")
    parser.add_argument(
        "--glossary",
        type=Path,
        default=Path(__file__).resolve().parent / "data" / "league_glossary.json",
    )
    parser.add_argument("--version", help="Optional Riot Data Dragon patch override")
    args = parser.parse_args()
    result = seed(args.glossary, args.version)
    counts: dict[str, int] = {}
    for term in result["terms"]:
        category = str(term.get("category", "learned"))
        counts[category] = counts.get(category, 0) + 1
    print(f"Seeded {len(result['terms'])} local terms from Riot patch {result['catalog']['patch']}.")
    print(", ".join(f"{name}: {count}" for name, count in sorted(counts.items())))


if __name__ == "__main__":
    main()
