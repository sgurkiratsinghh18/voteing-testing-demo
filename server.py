#!/usr/bin/env python3
"""School Student Council Voting — simple local web application."""
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse
from datetime import datetime, timezone
import csv
import hashlib
import hmac
import io
import json
import os
import secrets
import threading
import time
import re
import shutil

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
DATA_FILE = ROOT / "data.json"


def load_dotenv():
    env_path = ROOT / ".env"
    if env_path.exists():
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_dotenv()
ADMIN_ID = os.environ.get("ADMIN_ID", "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
HASH_SECRET = os.environ.get("VOTER_HASH_SECRET", "")
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8000"))
if not ADMIN_ID or not ADMIN_PASSWORD:
    raise SystemExit("Missing ADMIN_ID or ADMIN_PASSWORD. Set them in .env.")
if len(HASH_SECRET) < 32:
    raise SystemExit("VOTER_HASH_SECRET must be at least 32 characters. Set it in .env.")

HOUSES = ["Blue House", "Green House", "Yellow House", "Red House"]
POSITION_DEFS = [
    {"id": "head_boy", "label": "Head Boy", "house_required": False},
    {"id": "head_girl", "label": "Head Girl", "house_required": False},
    {"id": "house_captain_boys", "label": "House Captain — Boys", "house_required": True},
    {"id": "house_captain_girls", "label": "House Captain — Girls", "house_required": True},
    {"id": "house_vice_captain_boys", "label": "House Vice-Captain — Boys", "house_required": True},
    {"id": "house_vice_captain_girls", "label": "House Vice-Captain — Girls", "house_required": True},
]


def fresh_data():
    # Fictional demo nominees and test voters make the site immediately testable.
    # These entries are clearly marked as DEMO in the student and admin interfaces.
    demo_candidates = {
        "head_boy": [
            ("Aarav Sharma", "11-C", "12", ""),
            ("Vivaan Patel", "11-B", "8", ""),
            ("Arjun Verma", "11-A", "15", ""),
        ],
        "head_girl": [
            ("Ananya Singh", "11-C", "7", ""),
            ("Aadhya Jain", "11-B", "11", ""),
            ("Siya Gupta", "11-A", "4", ""),
        ],
        "house_captain_boys": [
            ("Ayaan Khanna", "11-C", "21", "Blue House"),
            ("Rohan Das", "11-B", "17", "Green House"),
            ("Kabir Mehta", "11-A", "9", "Yellow House"),
            ("Ishaan Roy", "11-C", "14", "Red House"),
        ],
        "house_captain_girls": [
            ("Kiara Nair", "11-C", "6", "Blue House"),
            ("Myra Sahu", "11-B", "10", "Green House"),
            ("Diya Sharma", "11-A", "13", "Yellow House"),
            ("Pari Malhotra", "11-C", "5", "Red House"),
        ],
        "house_vice_captain_boys": [
            ("Dev Malhotra", "11-B", "19", "Blue House"),
            ("Aditya Rao", "11-C", "18", "Green House"),
            ("Reyansh Jain", "11-A", "22", "Yellow House"),
            ("Rudra Sen", "11-B", "16", "Red House"),
        ],
        "house_vice_captain_girls": [
            ("Avni Kapoor", "11-B", "3", "Blue House"),
            ("Navya Mishra", "11-C", "8", "Green House"),
            ("Tara Joshi", "11-A", "2", "Yellow House"),
            ("Riya Bose", "11-B", "12", "Red House"),
        ],
    }
    positions = []
    for definition in POSITION_DEFS:
        candidates = []
        for name, student_class, roll_no, house in demo_candidates[definition["id"]]:
            candidates.append({
                "id": "demo_" + secrets.token_hex(6),
                "name": name,
                "class": student_class,
                "roll_no": roll_no,
                "house": house,
            })
        positions.append({**definition, "candidates": candidates})

    demo_students = [
        ("11-C", "901", "Blue House"),
        ("11-C", "902", "Green House"),
        ("11-C", "903", "Yellow House"),
        ("11-C", "904", "Red House"),
    ]
    demo_hashes = [voter_digest(student_class, roll_no) for student_class, roll_no, _ in demo_students]
    demo_houses = {
        voter_digest(student_class, roll_no): house
        for student_class, roll_no, house in demo_students
    }
    return {
        "version": 3,
        "title": "St. Joseph's Sr. Sec. School Student Council Election",
        "open": False,
        "demo_data": True,
        "positions": positions,
        "eligible_hashes": demo_hashes,
        "eligible_houses": demo_houses,
        "voted_hashes": [],
        "vote_counts": {},
        "total_ballots": 0,
    }


lock = threading.RLock()
sessions = {}  # token -> expiry time
login_failures = {}  # remote address -> (count, locked_until)


def load_data():
    if not DATA_FILE.exists():
        return fresh_data()
    try:
        saved = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        if not isinstance(saved, dict):
            raise ValueError("The data file is not a valid election data object.")
        if saved.get("version") == 2:
            # The previous version combined the four house roles and did not record nominee gender.
            # Preserve its data as a backup and start a clean election rather than misclassifying nominees.
            backup = ROOT / "data.before_house_role_update.json"
            if not backup.exists():
                shutil.copy2(DATA_FILE, backup)
            return fresh_data()
        if saved.get("version") != 3:
            raise ValueError("This data file is from a different website version. Keep a backup and use a fresh folder.")
        saved.setdefault("eligible_houses", {})
        saved.setdefault("demo_data", False)
        return saved
    except Exception as exc:
        raise SystemExit(f"Could not read data.json safely: {exc}")


def save_data():
    temp = DATA_FILE.with_suffix(".json.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(DATA_FILE)


def normalized(value):
    return re.sub(r"\s+", " ", str(value or "").strip()).upper()


def voter_digest(student_class, roll_no):
    raw = f"{normalized(student_class)}|{normalized(roll_no)}".encode("utf-8")
    return hmac.new(HASH_SECRET.encode("utf-8"), raw, hashlib.sha256).hexdigest()


# Load only after voter_digest is defined because the fresh demo register is hashed here.
data = load_data()


def candidate_tallies():
    rows = []
    for position in data["positions"]:
        total = 0
        candidates = []
        for candidate in position["candidates"]:
            votes = int(data.get("vote_counts", {}).get(candidate["id"], 0))
            total += votes
            candidates.append({**candidate, "votes": votes})
        for candidate in candidates:
            candidate["percent"] = round(candidate["votes"] * 100 / total, 1) if total else 0
        rows.append({"id": position["id"], "label": position["label"], "candidates": candidates, "total_votes": total})
    return rows


if not DATA_FILE.exists() or json.loads(DATA_FILE.read_text(encoding="utf-8")).get("version") != 3:
    save_data()


class Handler(BaseHTTPRequestHandler):
    server_version = "SchoolElection/3.0"

    def log_message(self, fmt, *args):
        # Do not log request bodies or student roll numbers.
        print("[%s] %s" % (self.log_date_time_string(), fmt % args))

    def _headers(self, content_type="application/json; charset=utf-8", status=200, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        if extra:
            for key, value in extra.items():
                self.send_header(key, value)
        self.end_headers()

    def _json(self, payload, status=200, extra=None):
        self._headers(status=status, extra=extra)
        self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None
        if length <= 0 or length > 600_000:
            return None
        if self.headers.get_content_type() != "application/json":
            return None
        try:
            obj = json.loads(self.rfile.read(length).decode("utf-8"))
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None

    def _cookies(self):
        result = {}
        for part in self.headers.get("Cookie", "").split(";"):
            if "=" in part:
                key, value = part.strip().split("=", 1)
                result[key] = value
        return result

    def _is_admin(self):
        token = self._cookies().get("school_election_session", "")
        with lock:
            expiry = sessions.get(token)
            if expiry and expiry > time.time():
                return True
            sessions.pop(token, None)
        return False

    def _require_admin(self):
        if not self._is_admin():
            self._json({"error": "Please sign in as an administrator."}, 401)
            return False
        return True

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/healthz":
            self._json({"ok": True})
            return
        if path in ("/", "/index.html"):
            page = PUBLIC / "index.html"
            self._headers("text/html; charset=utf-8")
            self.wfile.write(page.read_bytes())
            return
        if path == "/school-logo.webp":
            image_path = PUBLIC / "school-logo.webp"
            self._headers("image/webp")
            self.wfile.write(image_path.read_bytes())
            return
        if path == "/api/public":
            with lock:
                self._json({
                    "title": data["title"],
                    "open": bool(data.get("open")),
                    "demo_data": bool(data.get("demo_data")),
                    "positions": [{"id": p["id"], "label": p["label"], "house_required": bool(p.get("house_required")), "candidates": p["candidates"]} for p in data["positions"]],
                })
            return
        if path == "/api/admin/data":
            if not self._require_admin():
                return
            with lock:
                self._json({
                    "title": data["title"],
                    "open": bool(data.get("open")),
                    "demo_data": bool(data.get("demo_data")),
                    "positions": candidate_tallies(),
                    "total_ballots": int(data.get("total_ballots", 0)),
                    "eligible_count": len(data.get("eligible_hashes", [])),
                    "voted_count": len(data.get("voted_hashes", [])),
                    "roster_enforced": bool(data.get("eligible_hashes")),
                })
            return
        if path == "/api/admin/export":
            if not self._require_admin():
                return
            with lock:
                positions = candidate_tallies()
                stream = io.StringIO()
                writer = csv.writer(stream)
                writer.writerow(["Position", "Student Name", "Class", "Roll No.", "House", "Votes", "Percentage"])
                for position in positions:
                    for candidate in position["candidates"]:
                        writer.writerow([position["label"], candidate["name"], candidate["class"], candidate["roll_no"], candidate.get("house", ""), candidate["votes"], f'{candidate["percent"]}%'])
                payload = stream.getvalue().encode("utf-8-sig")
            self._headers("text/csv; charset=utf-8", extra={"Content-Disposition": "attachment; filename=school-election-results.csv"})
            self.wfile.write(payload)
            return
        self._json({"error": "Not found."}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        body = self._read_json()
        if body is None:
            self._json({"error": "Invalid request."}, 400)
            return

        if path == "/api/admin/login":
            remote = self.client_address[0]
            now = time.time()
            with lock:
                attempts, locked_until = login_failures.get(remote, (0, 0))
                if locked_until > now:
                    self._json({"error": "Too many attempts. Try again in 10 minutes."}, 429)
                    return
            supplied_id = str(body.get("admin_id", ""))
            supplied_password = str(body.get("password", ""))
            valid = hmac.compare_digest(supplied_id.encode(), ADMIN_ID.encode()) and hmac.compare_digest(supplied_password.encode(), ADMIN_PASSWORD.encode())
            if not valid:
                with lock:
                    attempts, _ = login_failures.get(remote, (0, 0))
                    attempts += 1
                    login_failures[remote] = (attempts, now + 600 if attempts >= 5 else 0)
                self._json({"error": "Admin ID or password is incorrect."}, 401)
                return
            with lock:
                login_failures.pop(remote, None)
                token = secrets.token_urlsafe(32)
                sessions[token] = now + 8 * 60 * 60
            cookie = f"school_election_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800"
            if self.headers.get("X-Forwarded-Proto", "").lower() == "https":
                cookie += "; Secure"
            self._json({"ok": True}, extra={"Set-Cookie": cookie})
            return

        if path == "/api/admin/logout":
            token = self._cookies().get("school_election_session", "")
            with lock:
                sessions.pop(token, None)
            self._json({"ok": True}, extra={"Set-Cookie": "school_election_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"})
            return

        if path == "/api/vote":
            student_class = str(body.get("student_class", "")).strip()
            roll_no = str(body.get("roll_no", "")).strip()
            student_house = str(body.get("student_house", "")).strip()
            selections = body.get("selections")
            if not student_class or len(student_class) > 24 or not roll_no or len(roll_no) > 24 or student_house not in HOUSES:
                self._json({"error": "Enter a valid class, roll number and house."}, 400)
                return
            if not isinstance(selections, dict):
                self._json({"error": "Please select one student in each position."}, 400)
                return
            with lock:
                if not data.get("open"):
                    self._json({"error": "Voting is currently closed."}, 403)
                    return
                expected_ids = {p["id"] for p in data["positions"]}
                if set(selections.keys()) != expected_ids:
                    self._json({"error": "Please vote in all six positions."}, 400)
                    return
                available = {p["id"]: {c["id"]: c for c in p["candidates"]} for p in data["positions"]}
                for position in data["positions"]:
                    position_id = position["id"]
                    candidate = available.get(position_id, {}).get(selections.get(position_id))
                    if not candidate:
                        self._json({"error": "One of your candidate selections is invalid. Refresh and try again."}, 400)
                        return
                    if position.get("house_required") and candidate.get("house") != student_house:
                        self._json({"error": f"You can only vote for candidates in your selected house ({student_house})."}, 403)
                        return
                digest = voter_digest(student_class, roll_no)
                eligible = set(data.get("eligible_hashes", []))
                if eligible and digest not in eligible:
                    self._json({"error": "This class and roll number are not on the school's eligible voter list. Please check with a teacher."}, 403)
                    return
                registered_house = data.get("eligible_houses", {}).get(digest)
                if registered_house and registered_house != student_house:
                    self._json({"error": f"The school register lists you in {registered_house}. Please select that house."}, 403)
                    return
                already_voted = set(data.get("voted_hashes", []))
                if digest in already_voted:
                    self._json({"error": "A vote has already been submitted using this class and roll number."}, 409)
                    return
                data.setdefault("voted_hashes", []).append(digest)
                counts = data.setdefault("vote_counts", {})
                for candidate_id in selections.values():
                    counts[candidate_id] = int(counts.get(candidate_id, 0)) + 1
                data["total_ballots"] = int(data.get("total_ballots", 0)) + 1
                save_data()
            self._json({"ok": True, "message": "Your vote has been submitted successfully. Thank you!"})
            return

        if path.startswith("/api/admin/") and not self._require_admin():
            return

        if path == "/api/admin/setup":
            positions = body.get("positions")
            eligible_text = str(body.get("eligible_students", ""))
            if not isinstance(positions, list):
                self._json({"error": "Candidate information is missing."}, 400)
                return
            if len(eligible_text) > 250_000:
                self._json({"error": "The eligible student list is too large."}, 400)
                return
            submitted = {str(p.get("id")): p for p in positions if isinstance(p, dict)}
            cleaned_positions = []
            for definition in POSITION_DEFS:
                source = submitted.get(definition["id"], {})
                raw_candidates = source.get("candidates", [])
                if not isinstance(raw_candidates, list) or len(raw_candidates) > 150:
                    self._json({"error": f"Too many candidates for {definition['label']}."}, 400)
                    return
                cleaned = []
                seen = set()
                for row in raw_candidates:
                    if not isinstance(row, dict):
                        continue
                    name = str(row.get("name", "")).strip()
                    student_class = str(row.get("class", "")).strip()
                    roll_no = str(row.get("roll_no", "")).strip()
                    house = str(row.get("house", "")).strip()
                    if not name or len(name) > 80 or not student_class or len(student_class) > 24 or not roll_no or len(roll_no) > 24:
                        self._json({"error": f"Each candidate in {definition['label']} needs a name, class and roll number."}, 400)
                        return
                    if definition["house_required"] and house not in HOUSES:
                        self._json({"error": f"Each candidate in {definition['label']} must be assigned to Blue House, Green House, Yellow House or Red House."}, 400)
                        return
                    if not definition["house_required"] and house:
                        self._json({"error": f"Candidates for {definition['label']} must not have a house assigned."}, 400)
                        return
                    key = (normalized(name), normalized(student_class), normalized(roll_no), normalized(house))
                    if key in seen:
                        self._json({"error": f"Duplicate candidate entry found in {definition['label']}."}, 400)
                        return
                    seen.add(key)
                    cleaned.append({"id": "cand_" + secrets.token_hex(6), "name": name, "class": student_class, "roll_no": roll_no, "house": house})
                cleaned_positions.append({**definition, "candidates": cleaned})

            replace_eligible = bool(body.get("replace_eligible", False))
            if data.get("demo_data") and not replace_eligible:
                self._json({"error": "Demo mode is active. Tick 'Replace eligible student register' and enter your approved student list before saving official candidates."}, 400)
                return
            eligible_hashes = None
            eligible_houses = None
            if replace_eligible:
                eligible_hashes = []
                eligible_houses = {}
                seen_eligible = set()
                for line in eligible_text.splitlines():
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    parts = [part.strip() for part in line.split("|")]
                    if len(parts) not in (2, 3):
                        self._json({"error": "Eligible students must use: Class | Roll No. | House (house optional), one student per line."}, 400)
                        return
                    student_class, roll_no = parts[0], parts[1]
                    student_house = parts[2] if len(parts) == 3 else ""
                    if not student_class or not roll_no or len(student_class) > 24 or len(roll_no) > 24:
                        self._json({"error": "Check the class and roll number on your eligible student list."}, 400)
                        return
                    if student_house and student_house not in HOUSES:
                        self._json({"error": "Use Blue House, Green House, Yellow House or Red House in the eligible student list."}, 400)
                        return
                    digest = voter_digest(student_class, roll_no)
                    if digest not in seen_eligible:
                        seen_eligible.add(digest)
                        eligible_hashes.append(digest)
                    if student_house:
                        eligible_houses[digest] = student_house

            with lock:
                if int(data.get("total_ballots", 0)) > 0:
                    self._json({"error": "Candidate and voter lists are locked after voting starts. Reset the election before changing them."}, 409)
                    return
                data["positions"] = cleaned_positions
                if replace_eligible:
                    data["eligible_hashes"] = eligible_hashes
                    data["eligible_houses"] = eligible_houses
                data["demo_data"] = False
                data["vote_counts"] = {}
                data["title"] = str(body.get("title", "School Student Council Election")).strip()[:80] or "School Student Council Election"
                save_data()
            self._json({"ok": True, "eligible_count": len(data.get("eligible_hashes", []))})
            return

        if path == "/api/admin/status":
            desired = bool(body.get("open"))
            with lock:
                if desired:
                    for position in data["positions"]:
                        if not position["candidates"]:
                            self._json({"error": f"Add at least one candidate for {position['label']} before opening voting."}, 400)
                            return
                        if position.get("house_required"):
                            represented = {candidate.get("house") for candidate in position["candidates"]}
                            missing = [house for house in HOUSES if house not in represented]
                            if missing:
                                self._json({"error": f"Add at least one candidate for {position['label']} in: {', '.join(missing)}."}, 400)
                                return
                data["open"] = desired
                save_data()
            self._json({"ok": True})
            return

        if path == "/api/admin/reset":
            if str(body.get("confirm", "")) != "RESET":
                self._json({"error": "Type RESET to confirm."}, 400)
                return
            with lock:
                data["open"] = False
                data["voted_hashes"] = []
                data["vote_counts"] = {}
                data["total_ballots"] = 0
                save_data()
            self._json({"ok": True})
            return

        self._json({"error": "Not found."}, 404)


def main():
    print("\nSchool Student Council Election website is running")
    print(f"Open on this computer: http://localhost:{PORT}")
    if HOST == "0.0.0.0":
        print("Other devices on the same Wi-Fi can use this computer's local IP address.")
    print("Press Ctrl+C to stop.\n")
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
