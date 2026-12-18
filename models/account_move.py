from markupsafe import Markup, escape

from odoo import api, fields, models, _
from odoo.tools import float_compare, formatLang


class AccountMove(models.Model):
    """Extend account.move for invoice/bill-to-job traceability."""

    _inherit = "account.move"

    job_order_id = fields.Many2one(
        comodel_name="workshop.job.order",
        string="Workshop Job Order",
        index=True,
        ondelete="set null",
        copy=False,
    )
    workshop_spare_warning = fields.Html(
        string="Spare Part Change Warning",
        compute="_compute_workshop_spare_warning",
        help="Shown when an invoiced spare part quantity or unit price differs from the issued spare request.",
    )

    @api.depends(
        "invoice_line_ids.quantity",
        "invoice_line_ids.price_unit",
        "invoice_line_ids.workshop_origin_qty",
        "invoice_line_ids.workshop_origin_price",
        "invoice_line_ids.workshop_spare_line_id",
        "invoice_line_ids.product_id",
        "invoice_line_ids.display_type",
        "invoice_line_ids.currency_id",
        "invoice_line_ids.product_uom_id",
    )
    def _compute_workshop_spare_warning(self):
        header = _("Spare part quantity or unit price was changed from the issued spare request:")
        for move in self:
            messages = [
                message
                for message in (
                    line._workshop_spare_variance_message()
                    for line in move.invoice_line_ids
                )
                if message
            ]
            if messages:
                move.workshop_spare_warning = Markup("<br/>").join(
                    [escape(header)] + [escape(message) for message in messages]
                )
            else:
                move.workshop_spare_warning = False

    def write(self, vals):
        res = super().write(vals)
        jobs = self.mapped("job_order_id")
        if jobs:
            jobs._compute_release_payment()
        return res


class AccountMoveLine(models.Model):
    """Warn when an invoiced spare line no longer matches the issued spare request."""

    _inherit = "account.move.line"

    workshop_spare_line_id = fields.Many2one(
        comodel_name="workshop.spare.request.line",
        string="Spare Request Line",
        ondelete="set null",
        copy=True,
        index=True,
        help="Spare request line whose issued quantity and price were copied onto this invoice line.",
    )
    workshop_origin_qty = fields.Float(
        string="Spare Request Quantity",
        digits="Product Unit",
        copy=True,
        help="Quantity copied from the issued spare request when this invoice line was created.",
    )
    workshop_origin_price = fields.Float(
        string="Spare Request Unit Price",
        digits="Product Price",
        copy=True,
        help="Unit price copied from the issued spare request when this invoice line was created.",
    )
    workshop_spare_variance = fields.Boolean(
        string="Spare Qty or Price Changed",
        compute="_compute_workshop_spare_variance",
    )
    workshop_spare_warning = fields.Char(
        string="Spare Change",
        compute="_compute_workshop_spare_variance",
    )

    @api.depends(
        "quantity",
        "price_unit",
        "workshop_origin_qty",
        "workshop_origin_price",
        "workshop_spare_line_id",
        "product_id",
        "display_type",
        "currency_id",
        "product_uom_id",
    )
    def _compute_workshop_spare_variance(self):
        for line in self:
            message = line._workshop_spare_variance_message()
            line.workshop_spare_variance = bool(message)
            line.workshop_spare_warning = message or False

    def _workshop_spare_variance_message(self):
        """Describe a quantity or unit-price edit on a spare-request invoice line."""
        self.ensure_one()
        if not self.workshop_spare_line_id or self.display_type not in ("product", False):
            return False
        qty_rounding = self.product_uom_id.rounding or 0.01
        price_rounding = self.currency_id.rounding or 0.01
        qty_changed = float_compare(
            self.quantity or 0.0,
            self.workshop_origin_qty or 0.0,
            precision_rounding=qty_rounding,
        ) != 0
        price_changed = float_compare(
            self.price_unit or 0.0,
            self.workshop_origin_price or 0.0,
            precision_rounding=price_rounding,
        ) != 0
        if not qty_changed and not price_changed:
            return False
        product = self.product_id.display_name or self.name or _("Spare part")
        changes = []
        if qty_changed:
            changes.append(_(
                "quantity changed from %(origin)s to %(current)s"
            ) % {
                "origin": formatLang(self.env, self.workshop_origin_qty or 0.0, dp="Product Unit"),
                "current": formatLang(self.env, self.quantity or 0.0, dp="Product Unit"),
            })
        if price_changed:
            changes.append(_(
                "unit price changed from %(origin)s to %(current)s"
            ) % {
                "origin": formatLang(
                    self.env, self.workshop_origin_price or 0.0, currency_obj=self.currency_id
                ),
                "current": formatLang(
                    self.env, self.price_unit or 0.0, currency_obj=self.currency_id
                ),
            })
        return _("%(product)s: %(changes)s.") % {
            "product": product,
            "changes": "; ".join(changes),
        }
