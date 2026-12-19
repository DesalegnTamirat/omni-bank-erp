"""
Migration: v19.0.3.3.0 -> v19.0.3.4.0
Set a default helpdesk team so tickets created without an explicit team
still get auto-assigned (round-robin) when an agent is Available.
"""


def migrate(cr, version):
    # Pick the Contact Center team if it exists, otherwise the first active team.
    cr.execute("""
        SELECT id, operating_unit_id
        FROM helpdesk_ticket_team
        WHERE active = TRUE
        ORDER BY CASE WHEN name::text ILIKE '%Contact Center%' THEN 0 ELSE 1 END, id
        LIMIT 1;
    """)
    row = cr.fetchone()
    if not row:
        return
    team_id, ou_id = row

    # Upsert ICP params (insert if missing, update if present).
    for key, value in (
        ("bunna_helpdesk.default_team_id", str(team_id)),
        ("bunna_helpdesk.default_operating_unit_id", str(ou_id) if ou_id else None),
    ):
        if value is None:
            continue
        cr.execute(
            "SELECT id FROM ir_config_parameter WHERE key = %s", (key,)
        )
        existing = cr.fetchone()
        if existing:
            cr.execute(
                "UPDATE ir_config_parameter SET value = %s WHERE key = %s",
                (value, key),
            )
        else:
            cr.execute(
                "INSERT INTO ir_config_parameter (key, value) VALUES (%s, %s)",
                (key, value),
            )