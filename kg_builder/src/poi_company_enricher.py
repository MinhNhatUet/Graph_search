"""Enriches entities using matched POI/Company CSV AND direct 969k SQLite POI index with Province Conflict Guard."""
import csv
import json
import os
import re
import sqlite3
from collections import Counter

from ner_gazetteer import ascii_fold, brand_key, key, province_of, split_admin

GENERIC_TOKEN_SHARE = 0.003      # a token in >= 0.3% of all distinct heads says "kind of business or common name", not "which one"


def load_portal_metadata(old_csv: str | None, new_csv: str | None) -> dict[str, str]:
    """Maps canonical province name -> open data portal URL from the 63/34 province CSVs."""
    portals = {}
    for path, col in ((old_csv, "tinh_thanh_cu"), (new_csv, "tinh_thanh_moi")):
        if not path or not os.path.exists(path):
            continue
        with open(path, encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                p = province_of(row.get(col, ""))
                url = (row.get("url_chinh") or "").strip()
                if p and url:
                    portals[p] = url
    return portals


def _norm_poi_key(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9\s]", " ", ascii_fold(brand_key(s or ""))).split())


class PoiCompanyEnricher:
    """Combines pre-matched strict CSV (Company + POI) with direct head+address lookup over vn_places_offline.db."""

    def __init__(self, strict_csv_path: str | None, adm=None, poi_sqlite_path: str | None = None):
        self.by_id = {}
        self.adm = adm
        self.poi_sqlite_path = poi_sqlite_path if (poi_sqlite_path and os.path.exists(poi_sqlite_path)) else None
        self.sqlite_by_norm: dict[str, list[tuple]] = {}
        self.generic_tokens: set[str] = set()
        self.stats = Counter()
        if not strict_csv_path or not os.path.exists(strict_csv_path):
            return
        csv.field_size_limit(20 * 1024 * 1024)
        with open(strict_csv_path, encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                pe = int(row.get("poi_match_count") or 0)
                pv = int(row.get("poi_variant_exact_match_count") or 0)
                ce = int(row.get("company_match_count") or 0)
                cv = int(row.get("company_variant_exact_match_count") or 0)
                if not (pe or pv or ce or cv):
                    continue
                entry = {}
                if ce:
                    entry["companies"] = json.loads(row["company_attributes_json"] or "[]")
                    entry["company_tier"] = "exact"
                elif cv:
                    entry["companies"] = json.loads(row["company_variant_exact_attributes_json"] or "[]")
                    entry["company_tier"] = "variant_exact"
                if pe:
                    entry["pois"] = json.loads(row["poi_attributes_json"] or "[]")
                    entry["poi_tier"] = "exact"
                elif pv:
                    entry["pois"] = json.loads(row["poi_variant_exact_attributes_json"] or "[]")
                    entry["poi_tier"] = "variant_exact"
                self.by_id[row["id"]] = entry

    def prepare_head_index(self, candidate_heads: list[str]):
        """Streams vn_places_offline.db (969k POIs) in a single pass, indexing only head names present in dataset."""
        if not self.poi_sqlite_path:
            return
        all_norms = {_norm_poi_key(h) for h in candidate_heads}
        target_norms = {k for k in all_norms if len(k) >= 5}
        if not target_norms:
            return
        df = Counter(t for k in all_norms for t in set(k.split()))
        self.generic_tokens = {t for t, c in df.items() if c >= max(20, GENERIC_TOKEN_SHARE * len(all_norms))}
        conn = sqlite3.connect(self.poi_sqlite_path)
        cur = conn.cursor()
        sql = (
            "SELECT name, name_norm, raw_address, ward, district, province, "
            "phone, website, confidence, lat, lon, source_id FROM places"
        )
        for name, nnorm, raddr, ward, dist, prov, phone, web, conf, lat, lon, sid in cur.execute(sql):
            nk = " ".join(re.sub(r"[^a-z0-9\s]", " ", (nnorm or "").lower()).split())
            if nk not in target_norms:
                nk = _norm_poi_key(name)
                if nk not in target_norms:
                    continue
            pp = province_of(prov or "")
            if not pp:
                continue
            self.sqlite_by_norm.setdefault(nk, []).append(
                (
                    name,
                    raddr or "",
                    ward or "",
                    dist or "",
                    pp,
                    phone or "",
                    web or "",
                    float(conf or 0.75),
                    lat,
                    lon,
                    sid or "",
                    ascii_fold(raddr or ""),
                    ascii_fold(dist or ""),
                    brand_key(name),
                )
            )
        conn.close()
        self.stats["sqlite_indexed_unique_heads"] = len(self.sqlite_by_norm)

    def _same_or_merged_province(self, p1: str | None, p2: str | None) -> bool:
        if not p1 or not p2:
            return False
        if p1 == p2:
            return True
        if self.adm:
            if p2 in self.adm.merged_provinces(p1) or p1 in self.adm.merged_provinces(p2):
                return True
        return False

    def _company_province(self, comp: dict) -> str | None:
        area = comp.get("khu_vuc_theo_nguon") or ""
        p = province_of(area)
        if p:
            return p
        addr = comp.get("dia_chi") or ""
        segs = [s.strip() for s in addr.split(",") if s.strip()]
        for seg in reversed(segs):
            if key(seg) in ("viet nam", "việt nam"):
                continue
            p = province_of(seg)
            if p:
                return p
        return None

    def enrich(
        self,
        entity_ids: list[str],
        stated_province: str | None,
        head_name: str | None = None,
        stated_district: tuple[str, str] | None = None,
        stated_street: str | None = None,
        stated_house_no: str | None = None,
    ) -> dict:
        """Returns validated node attributes + optional geographic enrichment without cross-province contamination."""
        result = {"node_props": {}, "geo": None, "source": None, "confidence": 0.0, "evidence": None}
        merged_entry = None
        for eid in entity_ids:
            if eid in self.by_id:
                merged_entry = self.by_id[eid]
                break

        # 1. Company Registry Enrichment (Tax Code, Legal Form, Operating Status, Address)
        companies = (merged_entry or {}).get("companies") or []
        if companies:
            valid_comps = []
            for c in companies:
                cp = self._company_province(c)
                if stated_province and cp and not self._same_or_merged_province(stated_province, cp):
                    self.stats["company_province_conflict_blocked"] += 1
                    continue
                valid_comps.append((c, cp))
            if len(valid_comps) == 1 or (valid_comps and stated_province):
                c, cp = valid_comps[0]
                mst = (c.get("ma_so_thue") or "").strip()
                if mst:
                    result["node_props"]["tax_code"] = mst
                if c.get("loai_hinh"):
                    result["node_props"]["legal_form"] = c["loai_hinh"].strip()
                if c.get("tinh_trang"):
                    result["node_props"]["operating_status"] = c["tinh_trang"].strip()
                if c.get("ngay_dang_ky_hoac_giai_the"):
                    result["node_props"]["registered_date"] = c["ngay_dang_ky_hoac_giai_the"].strip()
                if c.get("url_nguon"):
                    result["node_props"]["source_url"] = c["url_nguon"].strip()
                if c.get("dia_chi") and not result["node_props"].get("address_text"):
                    result["node_props"]["address_text"] = c["dia_chi"].strip()
                self.stats["company_enriched"] += 1
                if not stated_province and cp and len(companies) == 1:
                    result["geo"] = self._parse_company_geo(c.get("dia_chi") or "", cp)
                    result["source"] = "company_registry"
                    result["confidence"] = 0.92 if merged_entry.get("company_tier") == "exact" else 0.85
                    result["evidence"] = f"company_registry MST={mst}"

        # 2. Pre-matched CSV POI Enrichment
        pois = (merged_entry or {}).get("pois") or []
        if pois:
            valid_pois = []
            for p in pois:
                pp = province_of(p.get("province") or "")
                if stated_province:
                    if pp and self._same_or_merged_province(stated_province, pp):
                        valid_pois.append((p, pp))
                    else:
                        self.stats["poi_province_conflict_blocked"] += 1
                else:
                    if len(pois) == 1 and p.get("_match_method") == "exact_name_or_alias" and pp:
                        valid_pois.append((p, pp))
                    else:
                        self.stats["poi_ambiguous_without_province_skipped"] += 1

            provs = {province_of(p.get("province") or "") for p in pois}
            if not stated_province and not valid_pois and len(pois) >= 2 and len(provs) == 1 and None not in provs and "" not in provs:
                result["geo"] = {"province": provs.pop(), "district_raw": "", "ward_raw": "", "raw_address": ""}
                result["source"], result["confidence"] = "poi_enrichment", 0.75
                result["evidence"] = f"poi_consensus n={len(pois)} same province"
                self.stats["poi_consensus_province"] += 1
            if len(valid_pois) == 1:
                p, pp = valid_pois[0]
                self._apply_poi_dict(result, p, pp)
                self.stats["poi_enriched"] += 1

        # 3. Direct SQLite 969k POI Lookup by Parsed Head + Street/District/Province (P2 Upgrade)
        if head_name and self.sqlite_by_norm and (result["geo"] is None or "lat" not in result["node_props"]):
            self._enrich_from_sqlite(result, head_name, stated_province, stated_district, stated_street, stated_house_no)

        return result

    def _enrich_from_sqlite(
        self,
        result: dict,
        head_name: str,
        stated_province: str | None,
        stated_district: tuple[str, str] | None,
        stated_street: str | None,
        stated_house_no: str | None,
    ):
        nk = _norm_poi_key(head_name)
        cands = self.sqlite_by_norm.get(nk)
        if not cands:
            return
        toks = nk.split()
        distinctive = [t for t in toks if t not in self.generic_tokens and not t.isdigit() and len(t) >= 2]
        if not distinctive and not (stated_street and stated_house_no):
            return

        st_fold = ascii_fold(stated_street) if stated_street else ""
        hn_fold = (stated_house_no or "").strip().lower()
        dist_fold = ascii_fold(stated_district[1]) if stated_district else ""
        head_diacritic = brand_key(head_name)

        def addr_matches(af: str) -> tuple[bool, bool]:
            st_ok = bool(st_fold and len(st_fold) >= 3 and st_fold in af)
            hn_ok = bool(hn_fold and re.search(rf"(?<![0-9a-z]){re.escape(hn_fold)}(?![0-9a-z])", af))
            return st_ok, hn_ok

        chosen = None
        if stated_province:
            same_p = [c for c in cands if self._same_or_merged_province(stated_province, c[4])]
            if not same_p:
                return
            if st_fold:
                exact_pin = [c for c in same_p if all(addr_matches(c[11]))]
                street_pin = [c for c in same_p if addr_matches(c[11])[0]]
                if len(exact_pin) == 1:
                    chosen = exact_pin[0]
                elif len(street_pin) == 1 and not hn_fold:
                    chosen = street_pin[0]
            if chosen is None and dist_fold:
                in_dist = [c for c in same_p if dist_fold in c[12] and c[13] == head_diacritic]
                if len(in_dist) == 1:
                    chosen = in_dist[0]
            if chosen is None and not st_fold and not dist_fold:
                exact_name = [c for c in same_p if c[13] == head_diacritic]
                if len(exact_name) == 1 and len(distinctive) >= 1:
                    chosen = exact_name[0]
        else:
            # Unlocated entity in branch_E: require either street+house anchor OR distinctive nationwide single-province match
            if st_fold:
                anchored = [c for c in cands if (all(addr_matches(c[11])) if hn_fold else addr_matches(c[11])[0] and c[13] == head_diacritic)]
                provs = {c[4] for c in anchored}
                if len(provs) == 1:
                    if len(anchored) == 1:
                        chosen = anchored[0]
                    elif result["geo"] is None:
                        result["geo"] = {"province": next(iter(provs)), "district_raw": "", "ward_raw": "", "raw_address": ""}
                        result["source"], result["confidence"] = "poi_enrichment", 0.80
                        result["evidence"] = f"sqlite_poi_street_consensus street={stated_street}"
                        self.stats["sqlite_poi_recovered_location"] += 1
                        return
            elif len(distinctive) >= 2 and len(toks) >= 2:
                exact_name = [c for c in cands if c[13] == head_diacritic]
                provs = {c[4] for c in exact_name}
                if len(provs) == 1 and result["geo"] is None:
                    # a name match without an address anchor is weak (the same name may belong to another business
                    # outside the DB), so it only gives the province, never one POI's coordinates or phone
                    result["geo"] = {"province": next(iter(provs)), "district_raw": "", "ward_raw": "", "raw_address": ""}
                    result["source"], result["confidence"] = "poi_enrichment", 0.76 if len(exact_name) >= 2 else 0.75
                    result["evidence"] = f"sqlite_poi_province_consensus n={len(exact_name)}"
                    self.stats["sqlite_poi_recovered_location"] += 1
                    return

        gp = (result["geo"] or {}).get("province")
        if chosen is not None and gp and not self._same_or_merged_province(gp, chosen[4]):
            self.stats["sqlite_poi_province_conflict_blocked"] += 1      # geo already set from another source
            return
        if chosen is not None:
            name, raddr, ward, dist, pp, phone, web, conf, lat, lon, sid, *_ = chosen
            if lat is not None and lon is not None and "lat" not in result["node_props"]:
                result["node_props"]["lat"] = round(float(lat), 6)
                result["node_props"]["lon"] = round(float(lon), 6)
            if phone and "phone" not in result["node_props"]:
                result["node_props"]["phone"] = phone.strip()
            if web and "website" not in result["node_props"]:
                result["node_props"]["website"] = web.strip()
            if raddr and not result["node_props"].get("address_text"):
                result["node_props"]["address_text"] = raddr.strip()
            self.stats["sqlite_poi_enriched"] += 1
            if result["geo"] is None:
                if not stated_province:
                    self.stats["sqlite_poi_recovered_location"] += 1
                result["geo"] = {
                    "province": pp,
                    "district_raw": dist.strip(),
                    "ward_raw": ward.strip(),
                    "raw_address": raddr.strip(),
                }
                result["source"] = "poi_enrichment"
                result["confidence"] = round(min(0.88, max(0.76, conf)), 3)
                result["evidence"] = f"vn_places_offline id={sid}"

    @staticmethod
    def _apply_poi_dict(result: dict, p: dict, pp: str):
        try:
            if p.get("lat") and p.get("lon"):
                result["node_props"]["lat"] = round(float(p["lat"]), 6)
                result["node_props"]["lon"] = round(float(p["lon"]), 6)
        except ValueError:
            pass
        if p.get("phone"):
            result["node_props"]["phone"] = p["phone"].strip()
        if p.get("website") and not result["node_props"].get("website"):
            result["node_props"]["website"] = p["website"].strip()
        if p.get("raw_address") and not result["node_props"].get("address_text"):
            result["node_props"]["address_text"] = p["raw_address"].strip()
        if result["geo"] is None and pp:
            result["geo"] = {
                "province": pp,
                "district_raw": (p.get("district") or "").strip(),
                "ward_raw": (p.get("ward") or "").strip(),
                "raw_address": (p.get("raw_address") or "").strip(),
            }
            result["source"] = "poi_enrichment"
            poi_conf = float(p.get("confidence") or 0.8)
            result["confidence"] = round(min(0.88, max(0.75, poi_conf)), 3)
            result["evidence"] = f"overture_poi id={p.get('source_id', '')}"

    @staticmethod
    def _parse_company_geo(addr: str, prov: str) -> dict:
        segs = [s.strip() for s in addr.split(",") if s.strip()]
        dist_raw, ward_raw, raw_street = "", "", ""
        for seg in segs:
            sp = split_admin(seg)
            if sp:
                if sp[0] == "district" and not dist_raw:
                    dist_raw = seg
                elif sp[0] == "ward" and not ward_raw:
                    ward_raw = seg
        if segs and not split_admin(segs[0]) and not province_of(segs[0]):
            raw_street = segs[0]
        return {"province": prov, "district_raw": dist_raw, "ward_raw": ward_raw, "raw_address": raw_street}
