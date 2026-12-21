# -*- coding: utf-8 -*-
"""Muat data delta live 18 - 21 Des 2026 (Customer, Master Product, Pre-costing, SO).
Hanya saat UPGRADE; aman diulang (pencocokan kunci alami + ir.model.data)."""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    rep = env['lpj.live.delta.loader'].load_all('live_delta_1221.json')
    _logger.info("lpj_design 1.14 data live 18-21 Des: %s", rep)
