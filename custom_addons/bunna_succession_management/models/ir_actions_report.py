# -*- coding: utf-8 -*-
import logging
from odoo import models

_logger = logging.getLogger(__name__)


class IrActionsReport(models.Model):
    _inherit = 'ir.actions.report'

    def _render_qweb_pdf(self, report_ref, res_ids=None, data=None):
        if isinstance(res_ids, int):
            res_ids = [res_ids]
        report_sudo = self._get_report(report_ref)
        if report_sudo.report_name == 'bunna_succession_management.report_succession_pdf_document' and res_ids:
            try:
                pdf_bytes = self.env['succession.report.wizard'].browse(res_ids)._render_reportlab_pdf()
                if pdf_bytes:
                    return pdf_bytes, 'pdf'
            except Exception as exc:
                _logger.warning("ReportLab succession PDF fallback to wkhtmltopdf: %s", exc)
        elif report_sudo.report_name == 'bunna_succession_management.report_candidate_assessment_pdf_document' and res_ids:
            try:
                pdf_bytes = self.env['succession.candidate'].browse(res_ids)._render_assessment_reportlab_pdf()
                if pdf_bytes:
                    return pdf_bytes, 'pdf'
            except Exception as exc:
                _logger.warning("ReportLab candidate PDF fallback to wkhtmltopdf: %s", exc)
        return super()._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)
