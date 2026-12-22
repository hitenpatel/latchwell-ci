"""Report, and with APPLY=1 set, the App Store metadata of Latchwell's editable version from a JSON file committed in
the app repo (docs/release/app-store-metadata.json). The version is the one named by version.versionString; with
APPLY it is created when missing. A version that is live or in review is never written. Without APPLY it only reads.
With SUBMIT=1 as well, and only when every write succeeded, the version is submitted for App Review.
AVAILABILITY_ONLY=1 reports just the storefront comparison and ignores APPLY and SUBMIT.
Never changes prices. Only initialises availability if no record exists. Secrets come from env."""
import base64, json, os, sys, time, urllib.request, urllib.error
from pathlib import Path
import jwt
from asc_availability import report_availability

BUNDLE = "app.latchwell.ios"
availability_only = os.environ.get("AVAILABILITY_ONLY") == "1"
apply = not availability_only and os.environ.get("APPLY") == "1"
submit = apply and os.environ.get("SUBMIT") == "1"
spec = json.loads(Path(sys.argv[1]).read_text()) if len(sys.argv) > 1 else {}
key = base64.b64decode(os.environ["ASC_KEY_B64"]).decode()
tok = jwt.encode({"iss": os.environ["ASC_ISSUER_ID"], "iat": int(time.time()), "exp": int(time.time()) + 600, "aud": "appstoreconnect-v1"},
                 key, algorithm="ES256", headers={"kid": os.environ["ASC_KEY_ID"], "typ": "JWT"})
API = "https://api.appstoreconnect.apple.com"

def call(method, path, body=None, fatal=True, missing_ok=False):
    req = urllib.request.Request(API + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read(); return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            if missing_ok and e.code == 404:
                return None
            # App Store Connect returned intermittent 500s on reads (2026-11-17); retry reads only, never writes.
            if method == "GET" and e.code >= 500 and attempt < 5:
                time.sleep(5 * 2 ** attempt); continue
            msg = f"{method} {path.split('?')[0]} -> {e.code}: {e.read()[:600].decode(errors='replace')}"
            if fatal: sys.exit(msg)
            print("  ", msg); return None

def show(label, attrs, keys=None):
    a = attrs or {}
    print(f"{label}:")
    for k in (keys or sorted(a)):
        v = a.get(k); v = (v[:70] + f"... ({len(v)} chars)") if isinstance(v, str) and len(v) > 80 else v
        print(f"    {k} = {v!r}")

apps = call("GET", "/v1/apps?limit=50&fields%5Bapps%5D=bundleId,name,primaryLocale,contentRightsDeclaration")["data"]
app = next(a for a in apps if a["attributes"]["bundleId"] == BUNDLE); A = app["id"]
# App-wide availability is independent of the version. Report it even before that version exists.
avail = report_availability(call, A, spec.get("availability"))
if availability_only:
    print("::notice::Read-only storefront report. Apply and submit are disabled.")
    sys.exit(0)
show("app", app["attributes"])

# Editable states; anything else (live, in review, pending release) is never written.
EDITABLE = {"PREPARE_FOR_SUBMISSION", "DEVELOPER_REJECTED", "REJECTED", "METADATA_REJECTED", "INVALID_BINARY"}
def vstate(vid):
    r = call("GET", f"/v1/appStoreVersions/{vid}?fields%5BappStoreVersions%5D=appVersionState", fatal=False)
    return r and r["data"]["attributes"].get("appVersionState")
vers = call("GET", f"/v1/apps/{A}/appStoreVersions?filter%5Bplatform%5D=IOS&fields%5BappStoreVersions%5D=versionString&limit=200")["data"]
for x in vers: print("appStoreVersion", x["attributes"]["versionString"], vstate(x["id"]))
want = (spec.get("version") or {}).get("versionString")
if apply and not want: sys.exit("version.versionString is required to write; nothing written")
match = [x for x in vers if x["attributes"]["versionString"] == want] if want else (vers if len(vers) == 1 else [])
if match: V = match[0]["id"]
elif apply and want:
    V = call("POST", "/v1/appStoreVersions", {"data": {"type": "appStoreVersions", "attributes": {"platform": "IOS", "versionString": want},
             "relationships": {"app": {"data": {"type": "apps", "id": A}}}}})["data"]["id"]
    print("created appStoreVersion", want)
else:
    print(f"no version {want or '(unnamed)'} to report on"); sys.exit(0)
VSTATE = vstate(V)
if apply and VSTATE not in EDITABLE: sys.exit(f"version {want} is {VSTATE}: not editable, metadata not written")

infos = call("GET", f"/v1/apps/{A}/appInfos?include=primaryCategory,secondaryCategory")
for inf in infos["data"]:
    rel = inf.get("relationships", {})
    print("appInfo", inf["id"][:8], "primary", (rel.get("primaryCategory", {}).get("data") or {}).get("id"),
          "secondary", (rel.get("secondaryCategory", {}).get("data") or {}).get("id"))
# A live app has two appInfos: the live one (read-only) and the one for the version being prepared.
def istate(iid):
    r = call("GET", f"/v1/appInfos/{iid}?fields%5BappInfos%5D=state", fatal=False)
    return r and r["data"]["attributes"].get("state")
istates = {inf["id"]: istate(inf["id"]) for inf in infos["data"]}
print("appInfo states", {k[:8]: v for k, v in istates.items()})
INFO_EDITABLE = {"PREPARE_FOR_SUBMISSION", "DEVELOPER_REJECTED", "REJECTED"}
info = next((inf for inf in infos["data"] if istates[inf["id"]] in INFO_EDITABLE), None)
if info is None:
    if apply: sys.exit(f"no editable appInfo (states {sorted(map(str, istates.values()))}); metadata not written")
    info = infos["data"][0]
ilocs = call("GET", f"/v1/appInfos/{info['id']}/appInfoLocalizations")["data"]
for l in ilocs: show(f"appInfoLocalization {l['attributes']['locale']}", l["attributes"], ["name", "subtitle", "privacyPolicyUrl", "privacyChoicesUrl"])
age = call("GET", f"/v1/appInfos/{info['id']}/ageRatingDeclaration", fatal=False)
if age: show("ageRatingDeclaration", age["data"]["attributes"])

for f in ["appVersionState", "appStoreState", "copyright", "releaseType", "earliestReleaseDate", "usesIdfa", "downloadable"]:
    r = call("GET", f"/v1/appStoreVersions/{V}?fields%5BappStoreVersions%5D={f}", fatal=False)
    print(f"version.{f} =", None if r is None else r["data"]["attributes"].get(f))
b = call("GET", f"/v1/appStoreVersions/{V}/build", fatal=False)
print("version.build =", b and b.get("data") and b["data"]["attributes"].get("version"))
vlocs = call("GET", f"/v1/appStoreVersions/{V}/appStoreVersionLocalizations")["data"]
for l in vlocs: show(f"versionLocalization {l['attributes']['locale']}", l["attributes"], ["description", "keywords", "promotionalText", "supportUrl", "marketingUrl", "whatsNew"])
rd = call("GET", f"/v1/appStoreVersions/{V}/appStoreReviewDetail", fatal=False)
show("appStoreReviewDetail", (rd or {}).get("data") and rd["data"]["attributes"], ["contactFirstName", "contactLastName", "contactEmail", "contactPhone", "demoAccountRequired", "notes"])

builds = call("GET", f"/v1/builds?filter%5Bapp%5D={A}&limit=5&sort=-uploadedDate&fields%5Bbuilds%5D=version,processingState,uploadedDate,expired")["data"]
for x in builds: print("build", x["attributes"])
iaps = call("GET", f"/v1/apps/{A}/inAppPurchasesV2?limit=20", fatal=False)
for x in (iaps or {}).get("data", []): print("iap", {k: x["attributes"].get(k) for k in ["productId", "name", "inAppPurchaseType", "state"]})
groups = call("GET", f"/v1/apps/{A}/subscriptionGroups?include=subscriptions", fatal=False)
for x in (groups or {}).get("included", []): print("subscription", {k: x["attributes"].get(k) for k in ["productId", "name", "state", "subscriptionPeriod"]})
for g in (groups or {}).get("data", []):
    gl = call("GET", f"/v1/subscriptionGroups/{g['id']}/subscriptionGroupLocalizations", fatal=False)
    print("subscription group", g["attributes"].get("referenceName"), "localizations", [(x["attributes"].get("locale"), x["attributes"].get("name"), x["attributes"].get("state")) for x in (gl or {}).get("data", [])])
pp = call("GET", f"/v1/apps/{A}/appPricePoints?filter%5Bterritory%5D=GBR&limit=1", fatal=False)
print("price points reachable", bool(pp))

ps = call("GET", f"/v1/apps/{A}/appPriceSchedule?include=baseTerritory", fatal=False)
print("priceSchedule", ps and (ps["data"]["relationships"]["baseTerritory"]["data"] or {}).get("id"))
for x in (groups or {}).get("included", []):
    pr = call("GET", f"/v1/subscriptions/{x['id']}/prices?limit=200&include=territory", fatal=False)
    print("subscription prices", x["attributes"]["productId"], sorted({d["relationships"]["territory"]["data"]["id"] for d in (pr or {}).get("data", [])})[:12], len((pr or {}).get("data", [])))

subs = call("GET", f"/v1/reviewSubmissions?filter%5Bapp%5D={A}&limit=5&include=items", fatal=False)
for x in (subs or {}).get("data", []): print("reviewSubmission", x["attributes"].get("state"), x["attributes"].get("submittedDate"), "items", len(x.get("relationships", {}).get("items", {}).get("data") or []))
for x in (subs or {}).get("included", []): print("  item", x["attributes"].get("state"))
if not apply or not spec:
    sys.exit(0)
print("\n=== APPLY ===")
failed = []
def write(label, method, path, body):
    r = call(method, path, body, fatal=False)
    print("ok  " if r is not None else "FAIL", label); failed.extend([] if r is not None else [label]); return r

write("app content rights", "PATCH", f"/v1/apps/{A}", {"data": {"type": "apps", "id": A, "attributes": spec["app"]}})
write("primary category", "PATCH", f"/v1/appInfos/{info['id']}", {"data": {"type": "appInfos", "id": info["id"],
      "relationships": {"primaryCategory": {"data": {"type": "appCategories", "id": spec["primaryCategory"]}}}}})
have = {l["attributes"]["locale"]: l for l in ilocs}
for loc, attrs in spec["appInfoLocalizations"].items():
    if loc in have:
        a = {k: v for k, v in attrs.items() if k != "name" or v != have[loc]["attributes"]["name"]}
        write(f"app info {loc}", "PATCH", f"/v1/appInfoLocalizations/{have[loc]['id']}", {"data": {"type": "appInfoLocalizations", "id": have[loc]["id"], "attributes": a}})
    else:
        write(f"app info {loc} (new)", "POST", "/v1/appInfoLocalizations", {"data": {"type": "appInfoLocalizations", "attributes": {"locale": loc, **attrs},
              "relationships": {"appInfo": {"data": {"type": "appInfos", "id": info["id"]}}}}})
have = {l["attributes"]["locale"]: l for l in vlocs}
for loc, attrs in spec["versionLocalizations"].items():
    if loc in have:
        write(f"version text {loc}", "PATCH", f"/v1/appStoreVersionLocalizations/{have[loc]['id']}", {"data": {"type": "appStoreVersionLocalizations", "id": have[loc]["id"], "attributes": attrs}})
    else:
        write(f"version text {loc} (new)", "POST", "/v1/appStoreVersionLocalizations", {"data": {"type": "appStoreVersionLocalizations", "attributes": {"locale": loc, **attrs},
              "relationships": {"appStoreVersion": {"data": {"type": "appStoreVersions", "id": V}}}}})
write("version attributes", "PATCH", f"/v1/appStoreVersions/{V}", {"data": {"type": "appStoreVersions", "id": V, "attributes": spec["version"]}})
bid = next((x["id"] for x in builds if x["attributes"]["version"] == spec["build"] and x["attributes"]["processingState"] == "VALID"), None)
if bid: write(f"build {spec['build']}", "PATCH", f"/v1/appStoreVersions/{V}/relationships/build", {"data": {"type": "builds", "id": bid}})
else: print("FAIL build", spec["build"], "not found or not processed"); failed.append("build")
if age: write("age rating", "PATCH", f"/v1/ageRatingDeclarations/{age['data']['id']}", {"data": {"type": "ageRatingDeclarations", "id": age["data"]["id"], "attributes": spec["ageRating"]}})
if rd and rd.get("data") and rd["data"]["attributes"].get("notes") == spec["reviewNotes"]:
    print("same review notes")
elif rd and rd.get("data"):
    write("review notes", "PATCH", f"/v1/appStoreReviewDetails/{rd['data']['id']}", {"data": {"type": "appStoreReviewDetails", "id": rd["data"]["id"], "attributes": {"notes": spec["reviewNotes"], "demoAccountRequired": False}}})
else:
    write("review notes (new)", "POST", "/v1/appStoreReviewDetails", {"data": {"type": "appStoreReviewDetails", "attributes": {"notes": spec["reviewNotes"], "demoAccountRequired": False},
          "relationships": {"appStoreVersion": {"data": {"type": "appStoreVersions", "id": V}}}}})
if spec.get("availability") and avail is None:
    # The API wants every territory listed, each marked available or not.
    on = set(spec["availability"])
    allt = [t["id"] for t in call("GET", "/v1/territories?limit=200")["data"]]
    missing = on - set(allt)
    if missing: print("FAIL unknown territories", missing); failed.append("availability")
    else:
        write("availability " + ",".join(sorted(on)) + f" (of {len(allt)})", "POST", "/v2/appAvailabilities", {
            "data": {"type": "appAvailabilities", "attributes": {"availableInNewTerritories": False},
                     "relationships": {"app": {"data": {"type": "apps", "id": A}},
                                       "territoryAvailabilities": {"data": [{"type": "territoryAvailabilities", "id": f"${{{t}}}"} for t in allt]}}},
            "included": [{"type": "territoryAvailabilities", "id": f"${{{t}}}", "attributes": {"available": t in on},
                          "relationships": {"territory": {"data": {"type": "territories", "id": t}}}} for t in allt]})
print("failed:", failed or "none")
if failed: sys.exit(1)
if submit:
    # Never reuse a draft submission: it may hold items someone else prepared. Stop and let the owner deal with it.
    open_subs = call("GET", f"/v1/reviewSubmissions?filter%5Bapp%5D={A}&filter%5Bplatform%5D=IOS&filter%5Bstate%5D=READY_FOR_REVIEW,WAITING_FOR_REVIEW,IN_REVIEW,UNRESOLVED_ISSUES")
    if open_subs.get("data"):
        sys.exit("an open review submission already exists (" + ", ".join(x["attributes"].get("state") or "?" for x in open_subs["data"]) +
                 "); metadata applied, not submitted. Finish or remove it in App Store Connect.")
    sid = call("POST", "/v1/reviewSubmissions", {"data": {"type": "reviewSubmissions", "attributes": {"platform": "IOS"},
               "relationships": {"app": {"data": {"type": "apps", "id": A}}}}})["data"]["id"]
    call("POST", "/v1/reviewSubmissionItems", {"data": {"type": "reviewSubmissionItems",
         "relationships": {"reviewSubmission": {"data": {"type": "reviewSubmissions", "id": sid}},
                           "appStoreVersion": {"data": {"type": "appStoreVersions", "id": V}}}}})
    items = call("GET", f"/v1/reviewSubmissions/{sid}/items?include=appStoreVersion")["data"]
    got = [((x.get("relationships", {}).get("appStoreVersion") or {}).get("data") or {}).get("id") for x in items]
    if got != [V]: sys.exit(f"review submission {sid} holds {got}, expected only {V}; not submitted")
    r = call("PATCH", f"/v1/reviewSubmissions/{sid}", {"data": {"type": "reviewSubmissions", "id": sid, "attributes": {"submitted": True}}})
    print("submitted for review:", want, "state", r["data"]["attributes"].get("state"))
