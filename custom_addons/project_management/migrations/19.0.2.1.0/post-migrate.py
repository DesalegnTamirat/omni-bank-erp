# -*- coding: utf-8 -*-
def migrate(cr, version):
    """Remap legacy 3-star priority values to the 5-point scale on upgrade.

    Old scale: '0'=Low, '1'=Normal, '2'=High, '3'=Urgent
    New scale: '0'=None, '1'=Low, '2'=Normal, '3'=Medium, '4'=High, '5'=Urgent
    """
    if not version:
        return
    mapping_sql = """
        UPDATE {table}
        SET priority = CASE priority
            WHEN '3' THEN '5'
            WHEN '2' THEN '4'
            WHEN '1' THEN '2'
            WHEN '0' THEN '1'
            ELSE priority
        END
        WHERE priority IN ('0', '1', '2', '3');
    """
    for table in ('pm_project', 'pm_task'):
        cr.execute(mapping_sql.format(table=table))
