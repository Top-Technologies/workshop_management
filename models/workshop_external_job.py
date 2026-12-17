from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools.float_utils import float_compare


class WorkshopExternalJob(models.Model):
    """Outsourced work on a job order: creates a purchase order and a vendor bill."""

    _name = "workshop.external.job"
    _description = "Workshop External Job"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"

    name = fields.Char(
        string="Reference",
        required=True,
        copy=False,
        readonly=True,
        default="New",
        index=True,
    )
    job_order_id = fields.Many2one(
        comodel_name="workshop.job.order",
        string="Job Order",
        required=True,
        ondelete="cascade",
        index=True,
    )
    partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Vendor",
        required=True,
        tracking=True,
    )
    description = fields.Char(
        string="Work Description",
        required=True,
    )
    product_id = fields.Many2one(
        comodel_name="product.product",
        string="Service",
        domain="[('type', '=', 'service')]",
        default=lambda self: self.env.ref(
            "workshop_management.product_workshop_external_job",
            raise_if_not_found=False,
        ),
    )
    quantity = fields.Float(string="Quantity", default=1.0, required=True)
    price_unit = fields.Monetary(string="Vendor Cost", required=True)
    currency_id = fields.Many2one(
        related="job_order_id.currency_id",
        readonly=True,
    )
    company_id = fields.Many2one(
        related="job_order_id.company_id",
        store=True,
        readonly=True,
    )
    purchase_order_id = fields.Many2one(
        comodel_name="purchase.order",
        string="Purchase Order",
        copy=False,
        readonly=True,
    )
    bill_id = fields.Many2one(
        comodel_name="account.move",
        string="Vendor Bill",
        copy=False,
        readonly=True,
    )
    state = fields.Selection(
        selection=[
            ("draft", "Draft"),
            ("ordered", "Purchase and Bill Created"),
        ],
        string="Status",
        default="draft",
        required=True,
        tracking=True,
        copy=False,
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "New") == "New":
                vals["name"] = self.env["ir.sequence"].next_by_code(
                    "workshop.external.job"
                ) or "New"
        return super().create(vals_list)

    def action_create_purchase_and_bill(self):
        """Confirm a service purchase and create the vendor bill for this job."""
        for rec in self:
            rec._create_purchase_and_bill()
        return True

    def _create_purchase_and_bill(self):
        self.ensure_one()
        if self.state != "draft":
            raise UserError(_("Purchase and bill already exist for %s.") % self.name)
        if not self.partner_id:
            raise UserError(_("Select the vendor."))
        if float_compare(self.quantity, 0.0, precision_digits=2) <= 0:
            raise UserError(_("Enter a quantity."))
        if float_compare(self.price_unit, 0.0, precision_digits=2) <= 0:
            raise UserError(_("Enter the vendor cost."))
        product = self.product_id or self.env.ref(
            "workshop_management.product_workshop_external_job",
            raise_if_not_found=False,
        )
        if not product:
            raise UserError(_("No outsourcing service product is configured."))

        purchase_env = self.env(su=True)
        po = purchase_env["purchase.order"].create({
            "partner_id": self.partner_id.id,
            "origin": "%s / %s" % (self.name, self.job_order_id.name),
            "job_order_id": self.job_order_id.id,
            "company_id": self.company_id.id,
        })
        purchase_env["purchase.order.line"].create({
            "order_id": po.id,
            "product_id": product.id,
            "name": self.description,
            "product_qty": self.quantity,
            "product_uom_id": product.uom_id.id,
            "price_unit": self.price_unit,
            "date_planned": fields.Datetime.now(),
        })
        po.button_confirm()
        po.action_create_invoice()
        bill = po.invoice_ids[:1]
        if not bill:
            raise UserError(_("The purchase was confirmed but no vendor bill was created."))
        bill.write({
            "job_order_id": self.job_order_id.id,
            "invoice_origin": "%s / %s" % (self.name, self.job_order_id.name),
        })
        self.write({
            "product_id": product.id,
            "purchase_order_id": po.id,
            "bill_id": bill.id,
            "state": "ordered",
        })
        self.message_post(body=_(
            "Purchase %(po)s and vendor bill %(bill)s created for %(vendor)s."
        ) % {
            "po": po.display_name,
            "bill": bill.display_name,
            "vendor": self.partner_id.display_name,
        })
