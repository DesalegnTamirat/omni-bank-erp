# -*- coding: utf-8 -*-
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """
    Pre-migration: Bind existing categories, severity levels, policies, and articles
    to canonical ir_model_data XML IDs before bunna_regulation_seed_data.xml is loaded.
    This prevents duplicate key unique constraint errors on existing databases.
    """
    _logger.info("Running discipline_management pre-migration for version %s", version)

    # 1. Categories
    category_xml_map = {
        'CND': 'cat_conduct',
        'ATT': 'cat_attendance',
        'FRD': 'cat_fraud',
        'PRP': 'cat_property',
        'OPS': 'cat_operational',
        'REG': 'cat_statutory',
        'SUP': 'cat_supervisory',
    }
    for code, xml_id in category_xml_map.items():
        cr.execute("SELECT id FROM discipline_offense_category WHERE code = %s LIMIT 1", (code,))
        row = cr.fetchone()
        if row:
            cr.execute("""
                INSERT INTO ir_model_data (name, module, model, res_id, noupdate)
                VALUES (%s, 'discipline_management', 'discipline.offense.category', %s, true)
                ON CONFLICT (module, name) DO UPDATE SET res_id = EXCLUDED.res_id
            """, (xml_id, row[0]))

    # 2. Severity Levels
    for i in range(1, 6):
        code = f'level_{i}'
        xml_id = f'severity_level_{i}'
        cr.execute("SELECT id FROM discipline_severity_level WHERE code = %s LIMIT 1", (code,))
        row = cr.fetchone()
        if row:
            cr.execute("""
                INSERT INTO ir_model_data (name, module, model, res_id, noupdate)
                VALUES (%s, 'discipline_management', 'discipline.severity.level', %s, false)
                ON CONFLICT (module, name) DO UPDATE SET res_id = EXCLUDED.res_id
            """, (xml_id, row[0]))

    # 3. Policy Versions
    policy_xml_map = {
        'CBA-CH8-2024': 'policy_cba_ch8',
        'CBA-2026.1': 'policy_cba_ch8',
        'MGR-CH10-2024': 'policy_managerial_ch10',
        'MGR-2026.1': 'policy_managerial_ch10',
    }
    for vnum, xml_id in policy_xml_map.items():
        cr.execute("SELECT id FROM discipline_policy_version WHERE version_number = %s LIMIT 1", (vnum,))
        row = cr.fetchone()
        if row:
            cr.execute("""
                INSERT INTO ir_model_data (name, module, model, res_id, noupdate)
                VALUES (%s, 'discipline_management', 'discipline.policy.version', %s, true)
                ON CONFLICT (module, name) DO UPDATE SET res_id = EXCLUDED.res_id
            """, (xml_id, row[0]))

    # 4. Articles
    article_xml_map = {
        'Article 33.4': 'art_cba_33_4',
        '33.4': 'art_cba_33_4',
        'Article 33.5': 'art_cba_33_5',
        '33.5': 'art_cba_33_5',
        'Article 33.6': 'art_cba_33_6',
        '33.6': 'art_cba_33_6',
        'Article 33.7': 'art_cba_33_7',
        '33.7': 'art_cba_33_7',
        'Article 33.8': 'art_cba_33_8',
        '33.8': 'art_cba_33_8',
        'Article 33.9': 'art_cba_33_9',
        '33.9': 'art_cba_33_9',
        'Article 10.4.1': 'art_mgr_10_4_1',
        '10.4.1': 'art_mgr_10_4_1',
        'Article 10.4.2': 'art_mgr_10_4_2',
        '10.4.2': 'art_mgr_10_4_2',
        'Article 10.4.3': 'art_mgr_10_4_3',
        '10.4.3': 'art_mgr_10_4_3',
        'Article 10.5.1': 'art_mgr_10_5_1',
        '10.5.1': 'art_mgr_10_5_1',
    }
    for art_num, xml_id in article_xml_map.items():
        cr.execute("SELECT id FROM discipline_article WHERE article_number = %s LIMIT 1", (art_num,))
        row = cr.fetchone()
        if row:
            cr.execute("""
                INSERT INTO ir_model_data (name, module, model, res_id, noupdate)
                VALUES (%s, 'discipline_management', 'discipline.article', %s, true)
                ON CONFLICT (module, name) DO UPDATE SET res_id = EXCLUDED.res_id
            """, (xml_id, row[0]))

    _logger.info("discipline_management pre-migration complete: All canonical XML IDs registered.")
