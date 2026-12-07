"""वेगासाठी indexes (4-डिसें 2026) - फक्त शोध जलद, डेटा/निकाल बदलत नाही.
सुरुवातीला (main.py) व Import नंतर चालतो; CREATE INDEX IF NOT EXISTS म्हणून परत चालवलं तरी सुरक्षित.
टेबल/कॉलम नसेल (जुना DB) तर तो एक index सोडून बाकी तयार करतो."""
import logging

# (index नाव, टेबल, कॉलम्स)
SPEED_INDEXES = (
    ("ix_properties_village_id", "properties", ("village_id",)),
    ("ix_property_owner_association_owner_id", "property_owner_association", ("owner_id",)),
    ("ix_constructions_property_id", "constructions", ("property_id",)),
    ("ix_namuna9_receipts_n9_property", "namuna9_receipts", ("namuna9_id", "property_id")),
    ("ix_namuna9_property_association_n9_property", "namuna9_property_association", ("namuna9_id", "property_id")),
)


def _q(name):
    return '"' + name.replace('"', '""') + '"'


def ensure_speed_indexes(engine=None):
    """तयार झालेल्या/आधीच असलेल्या indexes ची संख्या परत."""
    if engine is None:
        from database import engine
    done = 0
    with engine.begin() as conn:
        for name, table, cols in SPEED_INDEXES:
            try:
                conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS %s ON %s (%s)"
                                     % (_q(name), _q(table), ", ".join(_q(c) for c in cols)))
                done += 1
            except Exception as e:  # टेबल/कॉलम नाही - बाकीचे चालू ठेवतो
                logging.warning("index %s not created: %s", name, e)
    return done
