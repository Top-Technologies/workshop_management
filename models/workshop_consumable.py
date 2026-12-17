from odoo import api, fields, models, tools, _
from odoo.exceptions import UserError
from odoo.tools.float_utils import float_compare


class WorkshopConsumableUsage(models.Model):
    """Quantity of an approved consumable taken by one job order."""

    _name = "workshop.consumable.usage"
    _description = "Job Consumable Usage"
    _order = "date desc, id desc"

    job_order_id = fields.Many2one(
        comodel_name="workshop.job.order",
        string="Job Order",
        required=True,
        ondelete="cascade",
        index=True,
    )
    product_id = fields.Many2one(
        comodel_name="product.product",
        string="Consumable",
        required=True,
        domain="[('type', '=', 'consu'), ('is_storable', '=', False)]",
    )
    qty = fields.Float(
        string="Quantity Used",
        required=True,
        default=1.0,
    )
    date = fields.Date(
        string="Date",
        required=True,
        default=fields.Date.context_today,
    )
    partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Customer",
        related="job_order_id.partner_id",
        store=True,
    )
    equipment_id = fields.Many2one(
        comodel_name="workshop.equipment",
        string="Vehicle / Machinery",
        related="job_order_id.equipment_id",
        store=True,
    )
    plate_number = fields.Char(
        string="Plate Number",
        related="equipment_id.plate_number",
    )
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        related="job_order_id.company_id",
        store=True,
        index=True,
    )
    allocation_ids = fields.One2many(
        comodel_name="workshop.consumable.usage.allocation",
        inverse_name="usage_id",
        string="Allocations",
    )
    currency_id = fields.Many2one(
        comodel_name="res.currency",
        related="company_id.currency_id",
    )

    @api.constrains("qty", "product_id")
    def _check_qty(self):
        for usage in self:
            if float_compare(usage.qty, 0.0, precision_digits=2) <= 0:
                raise UserError(_("Enter a quantity greater than zero."))
            if usage.product_id and usage.product_id.is_storable:
                raise UserError(_(
                    "%s tracks inventory. Use a Spare Parts Request for it."
                ) % usage.product_id.display_name)

    @api.model_create_multi
    def create(self, vals_list):
        usages = super().create(vals_list)
        usages._reallocate()
        if not self.env.context.get("skip_consumable_sale_sync"):
            usages._sync_sale_orders()
        return usages

    def write(self, vals):
        res = super().write(vals)
        if {"product_id", "qty", "job_order_id", "company_id"} & set(vals):
            self._reallocate()
            self._sync_sale_orders()
        return res

    def unlink(self):
        jobs = self.mapped("job_order_id")
        res = super().unlink()
        self._sync_jobs(jobs)
        return res

    def _approved_lines(self):
        self.ensure_one()
        return self.env["workshop.spare.request.line"].search([
            ("request_type", "=", "consumable"),
            ("product_id", "=", self.product_id.id),
            ("spare_request_id.state", "in", ["store_approved", "issued"]),
            ("spare_request_id.company_id", "=", self.company_id.id),
        ], order="spare_request_id, id")

    def _free_qty(self, line):
        self.ensure_one()
        taken = sum(
            line.allocation_ids.filtered(lambda alloc: alloc.usage_id != self).mapped("qty")
        )
        return max((line.qty_approved or 0.0) - taken, 0.0)

    def _reallocate(self):
        """Draw this usage from the oldest approved consumable lines."""
        Allocation = self.env["workshop.consumable.usage.allocation"].sudo()
        for usage in self:
            if not usage.product_id:
                continue
            lines = usage._approved_lines()
            remaining = usage.qty
            plan = []
            for line in lines:
                free = usage._free_qty(line)
                take = min(free, remaining)
                if float_compare(take, 0.0, precision_digits=2) > 0:
                    plan.append((line, take))
                    remaining -= take
                if float_compare(remaining, 0.0, precision_digits=2) <= 0:
                    break
            if float_compare(remaining, 0.0, precision_digits=2) > 0:
                available = sum(usage._free_qty(line) for line in lines)
                raise UserError(_(
                    "Not enough approved quantity for %(product)s. Available: %(qty)s."
                ) % {"product": usage.product_id.display_name, "qty": available})
            usage.allocation_ids.sudo().unlink()
            for line, take in plan:
                Allocation.create({
                    "usage_id": usage.id,
                    "spare_line_id": line.id,
                    "qty": take,
                })

    def _sync_sale_orders(self):
        self._sync_jobs(self.mapped("job_order_id"))

    @api.model
    def _sync_jobs(self, jobs):
        for job in jobs:
            so = job.sudo().sale_order_id
            if not so or so.state == "cancel":
                if job.consumable_usage_ids:
                    job.message_post(body=_(
                        "Consumables used on %s were not added to a sales order "
                        "because the job has no open sales order."
                    ) % job.display_name)
                continue
            so = so.sudo()
            locked = bool(so.locked)
            if locked:
                so.locked = False
            try:
                usages = job.consumable_usage_ids
                stale = so.order_line.filtered(
                    lambda line: line.workshop_consumable_usage_id
                    and line.workshop_consumable_usage_id.job_order_id == job
                    and line.workshop_consumable_usage_id not in usages
                )
                for line in stale:
                    if float_compare(line.qty_invoiced or 0.0, 0.0, precision_digits=2) <= 0:
                        line.unlink()
                    else:
                        line.write({"product_uom_qty": line.qty_invoiced})
                for product in usages.product_id:
                    product_usages = usages.filtered(
                        lambda usage: usage.product_id == product
                    ).sorted("id")
                    quote_qty = sum(so.order_line.filtered(
                        lambda line: not line.display_type
                        and line.product_id == product
                        and not line.workshop_spare_line_id
                        and not line.workshop_consumable_usage_id
                    ).mapped("product_uom_qty"))
                    pool = quote_qty
                    for usage in product_usages:
                        covered = min(pool, usage.qty)
                        pool -= covered
                        self._upsert_usage_sale_line(so, usage, usage.qty - covered)
            finally:
                if locked:
                    so.locked = True

    @api.model
    def _upsert_usage_sale_line(self, so, usage, qty):
        linked = so.order_line.filtered(
            lambda line: line.workshop_consumable_usage_id == usage
        )[:1]
        if float_compare(qty, 0.0, precision_digits=2) <= 0:
            if linked and float_compare(linked.qty_invoiced or 0.0, 0.0, precision_digits=2) <= 0:
                linked.unlink()
            elif linked and float_compare(linked.product_uom_qty, linked.qty_invoiced, precision_digits=2) > 0:
                linked.write({"product_uom_qty": linked.qty_invoiced})
            return
        quote = so.order_line.filtered(
            lambda line: not line.display_type
            and line.product_id == usage.product_id
            and not line.workshop_spare_line_id
            and not line.workshop_consumable_usage_id
        )[:1]
        price = quote.price_unit if quote else usage.product_id.list_price
        vals = {
            "name": _("%(product)s (used on %(job)s)") % {
                "product": usage.product_id.display_name,
                "job": usage.job_order_id.display_name,
            },
            "product_uom_qty": qty,
            "price_unit": price,
            "workshop_coverage": "billable",
            "discount": 0.0,
        }
        if linked:
            vals["product_uom_qty"] = max(qty, linked.qty_invoiced or 0.0)
            linked.write(vals)
            return
        so.env["sale.order.line"].create({
            **vals,
            "order_id": so.id,
            "product_id": usage.product_id.id,
            "product_uom_id": usage.product_id.uom_id.id,
            "workshop_consumable_usage_id": usage.id,
        })


class WorkshopConsumableUsageAllocation(models.Model):
    """Portion of one approved consumable line consumed by a job."""

    _name = "workshop.consumable.usage.allocation"
    _description = "Consumable Usage Allocation"

    usage_id = fields.Many2one(
        comodel_name="workshop.consumable.usage",
        string="Usage",
        required=True,
        ondelete="cascade",
        index=True,
    )
    spare_line_id = fields.Many2one(
        comodel_name="workshop.spare.request.line",
        string="Approved Line",
        required=True,
        ondelete="restrict",
        index=True,
    )
    qty = fields.Float(string="Quantity", required=True)
    product_id = fields.Many2one(
        related="spare_line_id.product_id",
        store=True,
    )


class WorkshopConsumableAvailability(models.Model):
    """Approved consumable quantity still available, with the jobs that used it."""

    _name = "workshop.consumable.availability"
    _description = "Consumable Availability"
    _auto = False
    _rec_name = "product_id"
    _order = "product_id"

    product_id = fields.Many2one(
        comodel_name="product.product",
        string="Consumable",
        readonly=True,
    )
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        readonly=True,
    )
    uom_id = fields.Many2one(
        comodel_name="uom.uom",
        string="Unit",
        related="product_id.uom_id",
    )
    qty_approved = fields.Float(string="Approved Qty", readonly=True)
    qty_used = fields.Float(string="Used Qty", readonly=True)
    qty_available = fields.Float(string="Available Qty", readonly=True)
    usage_ids = fields.Many2many(
        comodel_name="workshop.consumable.usage",
        string="Used On Jobs",
        compute="_compute_usage_ids",
    )

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE OR REPLACE VIEW workshop_consumable_availability AS (
                SELECT
                    MIN(line.id) AS id,
                    line.product_id AS product_id,
                    request.company_id AS company_id,
                    SUM(line.qty_approved) AS qty_approved,
                    SUM(line.qty_used) AS qty_used,
                    SUM(line.qty_approved - line.qty_used) AS qty_available
                FROM workshop_spare_request_line line
                JOIN workshop_spare_request request
                  ON request.id = line.spare_request_id
                WHERE request.request_type = 'consumable'
                  AND request.state IN ('store_approved', 'issued')
                  AND line.qty_approved > 0
                GROUP BY line.product_id, request.company_id
            )
        """)

    @api.depends("product_id", "company_id")
    def _compute_usage_ids(self):
        Usage = self.env["workshop.consumable.usage"]
        for rec in self:
            if not rec.product_id:
                rec.usage_ids = Usage
                continue
            rec.usage_ids = Usage.search([
                ("product_id", "=", rec.product_id.id),
                ("company_id", "=", rec.company_id.id),
            ])
