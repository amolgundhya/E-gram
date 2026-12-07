"""मालमत्ता QR (/namuna8/property_qrcode) - जतन केलेली PNG थेट द्यायची की आधी तपासायची.

QR मजकूर (अ.क्र., मालमत्ता क्र., मालक, भोगवटदार, क्षेत्रफळ, घरपट्टी, एकूण कर - Utility/qr_text.build_property_qr_text_short)
get_property_record() वरून बनतो. तो काढायला प्रत्येक QR ला ~25 ms लागतात; ९ क / लेख च्या viewer
मध्ये 916 बिलांचे QR म्हणजे दर वेळी 50-80 सेकंद. पण हा मजकूर फक्त डेटाबेस बदलला तरच बदलतो:
  - मालमत्ता / मालक / बांधकाम सेव्ह, Transfer, कर पुन्हा मोजा, Bulk Update, एकदाचे fixes,
  - अ.क्र. (sort_order - Serialize / Insert / जागा बदला / मालमत्ता delete - इतर मालमत्तांचाही),
  - Master दर / भारांक / checklist (एकूण कर लगेच बदलतो - कर साठवलेला नसून मोजला जातो),
  - Import (delete + insert),
किंवा तारीख बदलली (घसारा - चालू आकारणी वर्ष).

म्हणून प्रत्येक write-path मध्ये QR पुन्हा बनवायचा कोड न घालता (एखादा path राहून जुना QR
दिसण्याचा धोका) SQLite triggers वापरतो: खालच्या DENY यादीतली टेबलं सोडून (QR मजकुरावर ज्यांचा
परिणाम होत नाही - नमुना-9/7, दाखले, लॉग्ज...) प्रत्येक टेबलवर INSERT/UPDATE/DELETE झाला की
qr_cache_state.gen एकाने वाढतो. हे ORM, raw SQL, migration, दुसरी प्रोसेस (exe + main.py) - सगळ्यांना
लागू होतं, आणि त्याच transaction मध्ये.

property_qrcode: शेजारच्या qrcode.stamp मध्ये "gen|तारीख|PNG mtime|PNG size" - सगळं जुळलं तर
जतन केलेली PNG थेट (मधे काहीच बदललेलं नाही). न जुळल्यास पूर्वीसारखंच: मजकूर काढून तुलना,
वेगळा असेल तर PNG पुन्हा, आणि नवीन stamp. triggers नसले (उदा. टेबल पुन्हा बनवलं) तर stamp
कधीच जुळत नाही - म्हणजे पूर्वीसारखी प्रत्येक वेळी तपासणी.

नमुना-9 रकमा QR मजकुरात नाहीत (एकूण कर नमुना-8 हिशोबातून), म्हणून नमुना-9 टेबलं DENY मध्ये.
"""
import datetime
import logging
import os
import threading

from sqlalchemy import text

STATE_TABLE = "qr_cache_state"
# नमुना-8 संपादन (PUT) फक्त त्या मालमत्तेचा (व तिच्या मालकांच्या इतर मालमत्तांचा) QR बदलतो - त्या
# मालमत्तांचा स्वतःचा gen इथे (property_only_changes). सगळ्या गावाचे QR पुन्हा तपासायची गरज नाही.
PROP_TABLE = "qr_cache_prop"
# triggers फक्त suppress = 0 असताना gen वाढवतात. suppress = 1 फक्त PUT च्या transaction च्या आत
# (commit आधी परत 0) - commit झालेल्या DB मध्ये नेहमी 0.
_TRIGGER_WHEN = "WHEN (SELECT suppress FROM %s WHERE id = 1) = 0 " % STATE_TABLE
TRIGGER_PREFIX = "qrgen_"
# QR मजकुराचं स्वरूप (कोड) बदललं की हा बदलायचा - token बदलतो, जुने stamps जुळत नाहीत, प्रत्येक QR
# पुन्हा तपासून (मजकूर वेगळा -> PNG पुन्हा) नव्या स्वरूपात बनतो; जुना QR कधीच दिला जात नाही.
# "short2" = 23-नोव्हें 2026: क्षेत्रफळ/बांधकाम/खाली जागा/साल/कर ओळी (आधी 5 ओळी).
# "short3" = 2-डिसें 2026: फक्त अ.क्र./मालमत्ता क्र./मालक/भोगवटदार/एकूण कर, error correction M.
# "short4" = 2-डिसें 2026: लांब/अनेक मालक-भोगवटदार -> पहिलं नाव + " इ." (_qr_short_name).
# "short5" = 3-डिसें 2026: 9 ओळी - अ.क्र./मालमत्ता क्र./मालक/भोगवटदार/एकूण क्षेत्रफळ/बांधकाम (बेरीज)/साल/घरपट्टी/एकूण कर.
# "short6" = 3-डिसें 2026: तेच 9 मुद्दे, लहान लेबल्स (मा.क्र./भोगवट/क्षेत्रफळ), ":" भोवती जागा नाही, क्षेत्रफळ/बांधकाम एकक नाही.
# "short7" = 4-डिसें 2026: 8 ओळी (साल नाही), क्षेत्रफळ/बांधकाम चौ.फु. पूर्ण संख्या; मालमत्ता QR error correction L.
# "short8" = 4-डिसें 2026: 7 ओळी - बांधकाम ओळ काढली (अ.क्र./मा.क्र./मालक/भोगवट/क्षेत्रफळ/घरपट्टी/एकूण कर).
# "short9" = 4-डिसें 2026: N8 single पुन्हा 7 ओळी (ec=L) - मजकूर short8 सारखाच, फक्त cache नवा.
# "short10" = 6-डिसें 2026: 9K2 / VP 9K2 मालमत्ता QR 3 ओळी (fmt=3, ec=L, qz=2) - जतन केलेला मजकूर short8 सारखाच, cache नवा.
# "short11" = 7-डिसें 2026: दोन व्यक्ती -> "पहिल्याचं पूर्ण नाव, सौ <दुसऱ्याचं पहिलं नाव>" (_qr_short_name), " इ." फक्त 3+ / इतर.
# "short12" = 7-डिसें 2026: " इ." काढलं - 3+ व्यक्ती असल्या तरी फक्त पहिल्या दोघी.
# "short13" = 7-डिसें 2026: पहिली व्यक्ती फक्त पहिला शब्द + आडनाव (मधली नावं नाहीत, "(मयत)" राहतं).
# "short14" = 7-डिसें 2026: फक्त 4 ओळी - मा.धा.ना. (पहिल्याचं पूर्ण नाव / सौ <दुसऱ्याचं पहिलं नाव>), मा.क्र., एकूण क्षेत्रफळ, एकूण कर.
# "short15" = 7-डिसें 2026: 9K2 / VP 9K2 (fmt=3) मालमत्ता QR 2 ओळी - मा.क्र. + मा.धा.ना. (दाट झाल्यास पत्नी / मधलं नाव वगळून).
QR_TEXT_VERSION = "short15"

# QR मजकुरावर परिणाम न करणारी टेबलं - यांच्या बदलाने सगळे QR पुन्हा तपासायची गरज नाही.
# इथे नसलेलं प्रत्येक टेबल (नवीन टेबलसुद्धा) gen वाढवतं - शंका असेल तर तपासणी, जुना QR नाही.
DENY = {
    STATE_TABLE, PROP_TABLE,
    "namuna7", "namuna9", "namuna9_property_association", "namuna9_property_data",
    "namuna9_receipts", "namuna9_settings", "namuna9_year_setups",
    "outward_entries", "gram_panchayat_staff", "license", "migration_flags",
    "owner_history", "property_owner_history", "property_transfer_logs", "property_documents",
}


def _denied(table):
    return table in DENY or table.endswith("_certificates") or table.startswith("sqlite_")


def _q(name):
    return '"' + name.replace('"', '""') + '"'


def ensure_qr_cache(engine=None):
    """सुरुवातीला व Import नंतर: state टेबल + प्रत्येक (DENY सोडून) टेबलवर 3 triggers; gen एकाने
    वाढवतो (बंद असताना दुसऱ्या प्रोग्रामने DB बदलला असेल तर). परत चालवलं तरी सुरक्षित."""
    if engine is None:
        from database import engine
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS %s (id INTEGER PRIMARY KEY, gen INTEGER NOT NULL DEFAULT 0, "
            "triggers INTEGER NOT NULL DEFAULT 0)" % STATE_TABLE)
        conn.exec_driver_sql("INSERT OR IGNORE INTO %s (id, gen, triggers) VALUES (1, 0, 0)" % STATE_TABLE)
        state_cols = [r[1] for r in conn.exec_driver_sql("PRAGMA table_info(%s)" % STATE_TABLE).fetchall()]
        if "suppress" not in state_cols:
            conn.exec_driver_sql("ALTER TABLE %s ADD COLUMN suppress INTEGER NOT NULL DEFAULT 0" % STATE_TABLE)
        conn.exec_driver_sql("UPDATE %s SET suppress = 0 WHERE id = 1" % STATE_TABLE)
        conn.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS %s (property_id INTEGER PRIMARY KEY, gen INTEGER NOT NULL DEFAULT 0)" % PROP_TABLE)
        # जुने (suppress शिवायचे) triggers नव्या स्वरूपात पुन्हा
        for (name,) in conn.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='trigger' AND substr(name, 1, %d) = '%s' "
                "AND sql NOT LIKE '%%suppress%%'" % (len(TRIGGER_PREFIX), TRIGGER_PREFIX)).fetchall():
            conn.exec_driver_sql("DROP TRIGGER IF EXISTS %s" % _q(name))
        tables = [r[0] for r in conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        wanted = set()
        for t in tables:
            if _denied(t):
                continue
            for op, tag in (("INSERT", "ins"), ("UPDATE", "upd"), ("DELETE", "del")):
                name = "%s%s_%s" % (TRIGGER_PREFIX, t, tag)
                wanted.add(name)
                conn.exec_driver_sql(
                    "CREATE TRIGGER IF NOT EXISTS %s AFTER %s ON %s %sBEGIN "
                    "UPDATE %s SET gen = gen + 1 WHERE id = 1; END" % (_q(name), op, _q(t), _TRIGGER_WHEN, STATE_TABLE))
        # DENY मध्ये नंतर टाकलेल्या टेबलचे जुने triggers काढतो
        for (name,) in conn.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='trigger' AND substr(name, 1, %d) = '%s'"
                % (len(TRIGGER_PREFIX), TRIGGER_PREFIX)).fetchall():
            if name not in wanted:
                conn.exec_driver_sql("DROP TRIGGER IF EXISTS %s" % _q(name))
        conn.exec_driver_sql("UPDATE %s SET gen = gen + 1, triggers = %d WHERE id = 1" % (STATE_TABLE, len(wanted)))
    return len(wanted)


def current_token(db):
    """आत्ताचा cache token ("QR_TEXT_VERSION|gen|YYYY-MM-DD") किंवा None (state/triggers नाहीत - तपासणी करा).
    मजकूर काढायच्या आधी वाचायचा: मधे कोणी लिहिलं तर gen बदलतो आणि पुढच्या वेळी पुन्हा तपासणी."""
    try:
        row = db.execute(text(
            "SELECT s.gen, s.triggers, (SELECT count(*) FROM sqlite_master WHERE type='trigger' "
            "AND substr(name, 1, :n) = :p) FROM %s s WHERE s.id = 1" % STATE_TABLE),
            {"n": len(TRIGGER_PREFIX), "p": TRIGGER_PREFIX}).fetchone()
    except Exception:
        return None
    if not row or not row[1] or row[1] != row[2]:
        return None
    try:
        sup = db.execute(text("SELECT suppress FROM %s WHERE id = 1" % STATE_TABLE)).fetchone()
    except Exception:
        sup = None
    if sup is not None and sup[0]:
        return None   # (कधी अडकलंच तर) - प्रत्येक QR पूर्वीसारखा तपासा
    return "%s|%s|%s" % (QR_TEXT_VERSION, row[0], datetime.date.today().isoformat())


def _png_sig(png_path):
    st = os.stat(png_path)
    return "%d|%d" % (st.st_mtime_ns, st.st_size)


def stamp_path(png_path):
    return os.path.join(os.path.dirname(png_path), "qrcode.stamp")


def is_fresh(png_path, token):
    """token जुळला आणि PNG आपण तपासल्यापासून दुसऱ्या कोणी (उदा. सेव्ह/Transfer) बदललेली नाही."""
    if not token:
        return False
    try:
        with open(stamp_path(png_path), encoding="utf-8") as f:
            saved = f.read()
        return saved == token + "|" + _png_sig(png_path)
    except OSError:
        return False


def write_stamp(png_path, token):
    if not token:
        return
    try:
        path = stamp_path(png_path)
        tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(token + "|" + _png_sig(png_path))
        os.replace(tmp, path)
    except OSError:
        logging.exception("QR stamp could not be written: %s", png_path)


def property_token(db, property_id):
    """current_token + त्या मालमत्तेचा स्वतःचा gen (PUT ने वाढवलेला). gen नसेल/0 असेल तर current_token
    जसाच्या तसा (आधीचे stamps तसेच चालतात)."""
    token = current_token(db)
    if not token or property_id is None:
        return token
    try:
        row = db.execute(text("SELECT gen FROM %s WHERE property_id = :p" % PROP_TABLE), {"p": int(property_id)}).fetchone()
    except Exception:
        return token
    if row and row[0]:
        return "%s|p%s" % (token, row[0])
    return token


class property_only_changes(object):
    """नमुना-8 PUT साठी: या session च्या commits मधले बदल सगळ्या गावाचा gen वाढवत नाहीत; त्याऐवजी
    त्याच transaction मध्ये फक्त ही मालमत्ता + तिच्या (आधीच्या/नव्या/विनंतीतल्या) मालकांच्या सगळ्या
    मालमत्तांचा qr_cache_prop.gen वाढतो. काही अडलं (टेबल/कॉलम नाही, suppress आधीच 1) तर काहीच
    बदलत नाही - म्हणजे पूर्वीसारखं सगळ्या गावाचं. PUT मध्येच error आली आणि आधी एखादा commit
    झाला असेल तर शेवटी सगळ्या गावाचा gen वाढवतो (पूर्वीसारखंच सुरक्षित)."""

    def __init__(self, db, property_id, owner_ids=()):
        self.db = db
        self.pid = int(property_id)
        self.owner_ids = set()
        for o in owner_ids or ():
            try:
                self.owner_ids.add(int(o))
            except (TypeError, ValueError):
                pass
        self.active = False
        self._set = False
        self.commits = 0

    def __enter__(self):
        from sqlalchemy import event
        db = self.db
        try:
            sup = db.execute(text("SELECT suppress FROM %s WHERE id = 1" % STATE_TABLE)).fetchone()
            db.execute(text("SELECT count(*) FROM %s" % PROP_TABLE)).fetchone()
            trig = db.execute(text(
                "SELECT count(*), sum(sql LIKE '%%suppress%%') FROM sqlite_master WHERE type='trigger' "
                "AND substr(name, 1, :n) = :p"), {"n": len(TRIGGER_PREFIX), "p": TRIGGER_PREFIX}).fetchone()
            self.owner_ids.update(r[0] for r in db.execute(text(
                "SELECT owner_id FROM property_owner_association WHERE id = :p"), {"p": self.pid}).fetchall()
                if r[0] is not None)
        except Exception:
            return self
        # suppress commit झालेल्या DB मध्ये 0 हवा, आणि सगळे triggers नव्या स्वरूपात
        if sup is None or sup[0] or not trig or not trig[0] or trig[0] != trig[1]:
            return self
        event.listen(db, "before_flush", self._before_flush)
        event.listen(db, "before_commit", self._before_commit)
        event.listen(db, "after_rollback", self._after_rollback)
        self.active = True
        return self

    def _before_flush(self, session, flush_context, instances):
        if not self._set:
            session.execute(text("UPDATE %s SET suppress = 1 WHERE id = 1" % STATE_TABLE))
            self._set = True

    def _before_commit(self, session):
        session.flush()
        if not self._set:
            return
        owners = set(self.owner_ids)
        owners.update(r[0] for r in session.execute(text(
            "SELECT owner_id FROM property_owner_association WHERE id = :p"), {"p": self.pid}).fetchall()
            if r[0] is not None)
        self.owner_ids = owners
        props = {self.pid}
        if owners:
            props.update(r[0] for r in session.execute(text(
                "SELECT id FROM property_owner_association WHERE owner_id IN (%s)"
                % ",".join(str(int(o)) for o in owners))).fetchall() if r[0] is not None)
        for p in props:
            session.execute(text("INSERT OR IGNORE INTO %s (property_id, gen) VALUES (:p, 0)" % PROP_TABLE), {"p": p})
            session.execute(text("UPDATE %s SET gen = gen + 1 WHERE property_id = :p" % PROP_TABLE), {"p": p})
        session.execute(text("UPDATE %s SET suppress = 0 WHERE id = 1" % STATE_TABLE))
        self._set = False
        self.commits += 1

    def _after_rollback(self, session):
        self._set = False

    def __exit__(self, exc_type, exc, tb):
        if not self.active:
            return False
        from sqlalchemy import event
        db = self.db
        for name, fn in (("before_flush", self._before_flush), ("before_commit", self._before_commit),
                         ("after_rollback", self._after_rollback)):
            try:
                event.remove(db, name, fn)
            except Exception:
                pass
        self.active = False
        if exc_type is not None and self.commits:
            try:
                db.rollback()
                db.execute(text("UPDATE %s SET gen = gen + 1 WHERE id = 1" % STATE_TABLE))
                db.commit()
            except Exception:
                logging.exception("QR cache: could not mark all QRs stale after failed save")
        return False
