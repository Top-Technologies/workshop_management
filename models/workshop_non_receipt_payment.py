from odoo import fields, models


class WorkshopNonReceiptPayment(models.Model):
    """Customer-paid rework and other amounts recorded without a receipt."""

    _name = "workshop.non.receipt.payment"
    _description = "Workshop Non-Receipt Payment"
    _order = "date desc, id desc"

    job_order_id = fields.Many2one(
        comodel_name="workshop.job.order",
        string="Job Order",
        required=True,
        ondelete="cascade",
        index=True,
    )
    work_order_id = fields.Many2one(
        comodel_name="workshop.work.order",
        string="Work Dispatch",
        ondelete="set null",
        index=True,
    )
    partner_id = fields.Many2one(
        related="job_order_id.partner_id",
        string="Customer",
        store=True,
        readonly=True,
    )
    date = fields.Date(
        string="Date",
        default=fields.Date.context_today,
        required=True,
    )
    description = fields.Char(string="Description", required=True)
    amount = fields.Monetary(string="Amount", required=True)
    sale_order_id = fields.Many2one(
        comodel_name="sale.order",
        string="Sales Order",
        ondelete="set null",
    )
    sale_line_id = fields.Many2one(
        comodel_name="sale.order.line",
        string="Sales Order Line",
        ondelete="set null",
    )
    company_id = fields.Many2one(
        related="job_order_id.company_id",
        store=True,
        readonly=True,
    )
    currency_id = fields.Many2one(
        related="company_id.currency_id",
        readonly=True,
    )
