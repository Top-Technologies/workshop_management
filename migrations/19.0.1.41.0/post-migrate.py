# -*- coding: utf-8 -*-

from odoo import SUPERUSER_ID, api, fields


def migrate(cr, version):
    """Record consumables already issued on a job so the balance shows that job."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    lines = env["workshop.spare.request.line"].search([
        ("request_type", "=", "consumable"),
        ("spare_request_id.state", "in", ["store_approved", "issued"]),
        ("spare_request_id.job_order_id", "!=", False),
        ("qty_issued", ">", 0),
        ("allocation_ids", "=", False),
    ])
    Usage = env["workshop.consumable.usage"].with_context(
        skip_consumable_sale_sync=True
    )
    for line in lines:
        job = line.spare_request_id.job_order_id
        Usage.create({
            "job_order_id": job.id,
            "product_id": line.product_id.id,
            "qty": line.qty_issued,
            "date": fields.Date.to_date(line.create_date) or fields.Date.context_today(env),
        })
