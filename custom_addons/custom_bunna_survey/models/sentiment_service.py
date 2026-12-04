import re

from odoo import api, fields, models


class BunnaResponseTag(models.Model):
    _name = 'bunna.response.tag'
    _description = "Response Analysis Tag"
    _order = 'name'

    name = fields.Char(required=True, translate=True)
    color = fields.Integer(default=1)


class BunnaSentimentLexicon(models.Model):
    """Editable lexicon for rule-based sentiment analysis (English & local languages)."""

    _name = 'bunna.sentiment.lexicon'
    _description = "Sentiment Lexicon Entry"
    _order = 'language, polarity, word'

    word = fields.Char(required=True, index=True)
    polarity = fields.Selection([
        ('positive', 'Positive'),
        ('negative', 'Negative'),
    ], required=True, default='positive')
    weight = fields.Float(default=1.0)
    language = fields.Char(default='en', help="ISO language code (e.g. en, am).")
    active = fields.Boolean(default=True)


class BunnaSentimentService(models.AbstractModel):
    """Pluggable sentiment analysis service.

    Uses editable lexicon rules by default and exposes `_external_ai_analyze(text)`
    so an external AI/NLP provider can be plugged in via inheritance.
    """

    _name = 'bunna.sentiment.service'
    _description = "Sentiment Analysis Service"

    @api.model
    def _external_ai_analyze(self, text):
        """Hook for external AI sentiment providers. Return dict(label, score) or None."""
        return None

    @api.model
    def analyze_text(self, text):
        """Return {'label': 'positive'|'negative'|'neutral', 'score': float} without altering text."""
        if not text or not text.strip():
            return {'label': 'neutral', 'score': 0.0}

        external = self._external_ai_analyze(text)
        if external and external.get('label') in ('positive', 'negative', 'neutral'):
            return external

        tokens = re.findall(r"[\w']+", text.lower())
        if not tokens:
            return {'label': 'neutral', 'score': 0.0}

        entries = self.env['bunna.sentiment.lexicon'].sudo().search([('active', '=', True)])
        lexicon = {}
        for entry in entries:
            w = (entry.word or '').strip().lower()
            if w:
                sign = 1.0 if entry.polarity == 'positive' else -1.0
                lexicon[w] = sign * (entry.weight or 1.0)

        score = 0.0
        hits = 0
        for tok in tokens:
            if tok in lexicon:
                score += lexicon[tok]
                hits += 1

        normalized = round(score / max(hits, 1), 3) if hits else 0.0
        if normalized > 0.1:
            label = 'positive'
        elif normalized < -0.1:
            label = 'negative'
        else:
            label = 'neutral'
        return {'label': label, 'score': normalized}
