# -*- coding: utf-8 -*-
def migrate(cr, version):
    """Shift legacy 4-point probability/impact ('1'..'4') to 5-point ('2'..'5') and recompute severity."""
    if not version:
        return
    cr.execute("""
        UPDATE pm_project_risk
        SET probability = CASE probability
                WHEN '4' THEN '5'
                WHEN '3' THEN '4'
                WHEN '2' THEN '3'
                WHEN '1' THEN '2'
                ELSE probability
            END,
            impact = CASE impact
                WHEN '4' THEN '5'
                WHEN '3' THEN '4'
                WHEN '2' THEN '3'
                WHEN '1' THEN '2'
                ELSE impact
            END
        WHERE probability IN ('1', '2', '3', '4')
           OR impact IN ('1', '2', '3', '4');
    """)
    cr.execute("""
        UPDATE pm_project_risk
        SET severity = COALESCE(NULLIF(probability, ''), '1')::integer
                     * COALESCE(NULLIF(impact, ''), '1')::integer;
    """)
