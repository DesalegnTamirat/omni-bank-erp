# -*- coding: utf-8 -*-

import logging
from odoo import models

_logger = logging.getLogger(__name__)


def _sync_portal_for_vacancies(env, vacancies):
    """Safely trigger Assessment Portal publication sync for ranked vacancies."""
    if not vacancies:
        return
    try:
        pub_model = env.get("assessment.result.publication")
        if pub_model is not None:
            pub_model.sudo().sync_from_vacancy(vacancies, auto_publish=True)
    except Exception as exc:
        _logger.warning("Assessment Portal auto-sync skipped: %s", exc)


def _resolve_vacancies_from_selection(records):
    Vacancy = records.env["job.vacancy"].sudo()
    vacs = Vacancy
    for rec in records:
        if getattr(rec, "vacancy_id", False):
            vid = rec.vacancy_id if isinstance(rec.vacancy_id, int) else rec.vacancy_id.id
            if vid:
                v = Vacancy.browse(vid)
                if v.exists():
                    vacs |= v
                    continue
        vref = getattr(rec, "vacancy_reference", False)
        if vref:
            v = Vacancy.search([("reference", "=", vref)], limit=1)
            if v:
                vacs |= v
    return vacs


class JobVacancyPortalSync(models.Model):
    _inherit = "job.vacancy"

    def action_compute_and_rank(self):
        res = super().action_compute_and_rank()
        _sync_portal_for_vacancies(self.env, self)
        return res

    def action_notify_approval_committee(self):
        res = super().action_notify_approval_committee()
        _sync_portal_for_vacancies(self.env, self)
        return res


class InternalSelectionPortalSync(models.Model):
    _inherit = "new.internal.recruitment.selected"

    def action_compute_and_rank(self):
        res = super().action_compute_and_rank()
        _sync_portal_for_vacancies(self.env, _resolve_vacancies_from_selection(self))
        return res

    def notify_selection(self):
        res = super().notify_selection()
        _sync_portal_for_vacancies(self.env, _resolve_vacancies_from_selection(self))
        return res


class ExternalSelectionPortalSync(models.Model):
    _inherit = "external.recruitment.selected"

    def compute_weighted_score(self):
        res = super().compute_weighted_score()
        _sync_portal_for_vacancies(self.env, _resolve_vacancies_from_selection(self))
        return res

    def notify_selection(self):
        res = super().notify_selection()
        _sync_portal_for_vacancies(self.env, _resolve_vacancies_from_selection(self))
        return res


class CandidateScorePortalSync(models.Model):
    _inherit = "recruitment.candidate.score"

    def action_rank_candidates(self):
        vacancies = self.mapped("vacancy_id")
        res = super().action_rank_candidates()
        _sync_portal_for_vacancies(self.env, vacancies)
        return res

    def action_auto_select_candidates(self):
        vacancies = self.mapped("vacancy_id")
        res = super().action_auto_select_candidates()
        _sync_portal_for_vacancies(self.env, vacancies)
        return res


class SelectionMinutePortalSync(models.Model):
    _inherit = "recruitment.selection.minute"

    def action_load_candidates_from_vacancy(self):
        res = super().action_load_candidates_from_vacancy()
        _sync_portal_for_vacancies(self.env, self.mapped("vacancy_id"))
        return res

    def action_submit_to_committee(self):
        res = super().action_submit_to_committee()
        _sync_portal_for_vacancies(self.env, self.mapped("vacancy_id"))
        return res

    def _check_auto_approval(self):
        res = super()._check_auto_approval()
        approved = self.filtered(lambda m: m.state == "approved" and m.vacancy_id)
        if approved:
            _sync_portal_for_vacancies(self.env, approved.mapped("vacancy_id"))
        return res
