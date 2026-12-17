from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools.float_utils import float_compare


PER_DIEM_CHARGE_TYPES = [
    ("accommodation", "Accommodation"),
    ("food", "Food"),
    ("transport", "Transport"),
    ("fuel", "Fuel"),
    ("other", "Others"),
]

PER_DIEM_PRODUCT_XMLIDS = {
    "accommodation": "workshop_management.product_workshop_per_diem_accommodation",
    "food": "workshop_management.product_workshop_per_diem_food",
    "transport": "workshop_management.product_workshop_per_diem_transport",
    "fuel": "workshop_management.product_workshop_per_diem_fuel",
    "other": "workshop_management.product_workshop_per_diem_other",
}


class WorkshopPerDiemRequest(models.Model):
    """Per diem request created from a scheduled field visit."""

    _name = "workshop.per.diem.request"
    _description = "Workshop Per Diem Request"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"

    name = fields.Char(
        string="Per Diem No.",
        required=True,
        copy=False,
        readonly=True,
        default="New",
        index=True,
    )
    field_visit_id = fields.Many2one(
        comodel_name="workshop.field.visit",
        string="Field Visit",
        required=True,
        ondelete="cascade",
        index=True,
    )
    job_order_id = fields.Many2one(
        related="field_visit_id.job_order_id",
        store=True,
        readonly=True,
    )
    partner_id = fields.Many2one(
        related="field_visit_id.partner_id",
        store=True,
        readonly=True,
    )
    technician_id = fields.Many2one(
        related="field_visit_id.technician_id",
        store=True,
        readonly=True,
    )
    company_id = fields.Many2one(
        related="field_visit_id.company_id",
        store=True,
        readonly=True,
    )
    currency_id = fields.Many2one(
        related="company_id.currency_id",
        readonly=True,
    )
    scheduled_start = fields.Datetime(
        related="field_visit_id.scheduled_start",
        store=True,
        readonly=True,
    )
    line_ids = fields.One2many(
        comodel_name="workshop.per.diem.line",
        inverse_name="request_id",
        string="Charges",
    )
    amount_total = fields.Monetary(
        string="Total",
        compute="_compute_amount_total",
        store=True,
    )
    state = fields.Selection(
        selection=[
            ("draft", "Draft"),
            ("billed", "On Sales Order"),
        ],
        string="Status",
        default="draft",
        required=True,
        tracking=True,
        copy=False,
    )

    @api.depends("line_ids.amount")
    def _compute_amount_total(self):
        for rec in self:
            rec.amount_total = sum(rec.line_ids.mapped("amount"))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "New") == "New":
                vals["name"] = self.env["ir.sequence"].next_by_code(
                    "workshop.per.diem.request"
                ) or "New"
        return super().create(vals_list)

    def action_add_to_sale_order(self):
        """Put accommodation, food, transport, fuel, and other amounts on the job sales order."""
        for rec in self:
            rec._sync_to_sale_order()
        return True

    def _sync_to_sale_order(self):
        self.ensure_one()
        if not any(
            float_compare(line.amount, 0.0, precision_digits=2) > 0
            for line in self.line_ids
        ):
            raise UserError(_("Enter an amount on at least one per diem line."))
        job = self.job_order_id
        so = job.sudo().sale_order_id
        if not so or so.state == "cancel":
            raise UserError(_(
                "Job %s has no open sales order, so the per diem cannot be invoiced."
            ) % job.display_name)
        so = so.sudo()
        was_locked = bool(so.locked)
        if was_locked:
            so.locked = False
        try:
            for line in self.line_ids:
                line._upsert_sale_line(so)
        finally:
            if was_locked:
                so.locked = True
        self.state = "billed"
        body = _(
            "Per diem %s added to sales order %s for invoicing."
        ) % (self.name, so.display_name)
        self.message_post(body=body)
        so.message_post(body=body)
        if self.field_visit_id:
            self.field_visit_id.message_post(body=body)


class WorkshopPerDiemLine(models.Model):
    """One per diem charge: accommodation, food, transport, fuel, or others."""

    _name = "workshop.per.diem.line"
    _description = "Workshop Per Diem Line"
    _order = "id"

    request_id = fields.Many2one(
        comodel_name="workshop.per.diem.request",
        string="Per Diem Request",
        required=True,
        ondelete="cascade",
        index=True,
    )
    charge_type = fields.Selection(
        selection=PER_DIEM_CHARGE_TYPES,
        string="Charge",
        required=True,
    )
    description = fields.Char(string="Description", required=True)
    amount = fields.Monetary(string="Amount")
    currency_id = fields.Many2one(
        related="request_id.currency_id",
        readonly=True,
    )
    sale_line_id = fields.Many2one(
        comodel_name="sale.order.line",
        string="Sales Order Line",
        copy=False,
        readonly=True,
    )

    def _charge_product(self):
        self.ensure_one()
        xmlid = PER_DIEM_PRODUCT_XMLIDS.get(self.charge_type)
        product = self.env.ref(xmlid, raise_if_not_found=False) if xmlid else False
        return product or self.env["product.product"]

    def _upsert_sale_line(self, so):
        self.ensure_one()
        linked = self.sale_line_id
        if linked and linked.order_id != so:
            linked = self.env["sale.order.line"]
        if float_compare(self.amount, 0.0, precision_digits=2) <= 0:
            if linked and float_compare(linked.qty_invoiced or 0.0, 0.0, precision_digits=2) <= 0:
                linked.unlink()
                self.sale_line_id = False
            return
        product = self._charge_product()
        if not product:
            raise UserError(_("No sales product is configured for %s.") % self.charge_type)
        label = dict(PER_DIEM_CHARGE_TYPES).get(self.charge_type, self.description)
        vals = {
            "name": _("%(charge)s (%(request)s)") % {
                "charge": self.description or label,
                "request": self.request_id.name,
            },
            "product_uom_qty": 1.0,
            "price_unit": self.amount,
            "workshop_coverage": "billable",
            "discount": 0.0,
        }
        SaleLine = self.env(su=True)["sale.order.line"]
        if linked:
            if float_compare(linked.qty_invoiced or 0.0, 0.0, precision_digits=2) > 0:
                vals["product_uom_qty"] = max(1.0, linked.qty_invoiced)
            linked.sudo().write(vals)
            return
        self.sale_line_id = SaleLine.create({
            **vals,
            "order_id": so.id,
            "product_id": product.id,
            "product_uom_id": product.uom_id.id,
            "workshop_per_diem_line_id": self.id,
        })
