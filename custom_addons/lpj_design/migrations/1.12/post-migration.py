# -*- coding: utf-8 -*-
"""Muat data delta live (7 - 14 Des 2026) ke DB ini: Customer, Master Product,
Pre-costing, SO (draft / confirmed). Hanya saat UPGRADE (bukan install baru)."""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    rep = env['lpj.live.delta.loader'].load_all()
    _logger.info("lpj_design 1.12 data live: %s", rep)
