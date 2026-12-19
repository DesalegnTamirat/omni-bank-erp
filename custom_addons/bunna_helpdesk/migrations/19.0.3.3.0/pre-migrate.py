"""
Migration: v19.0.3.2.0 -> v19.0.3.3.0
Set Round-Robin auto-assignment on all existing teams.
"""


def migrate(cr, version):
    cr.execute("""
        UPDATE helpdesk_ticket_team
        SET assignment_method = 'round_robin'
        WHERE assignment_method IS NULL OR assignment_method = 'manual';
    """)
