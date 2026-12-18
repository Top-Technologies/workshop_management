from markupsafe import Markup, escape

from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools.float_utils import float_compare


SPARE_RETURN_REASONS = [
    ("unused", "Unused / leftover"),
    ("wrong_fit", "Does not fit"),
    ("defective", "Defective / damaged"),
]
SPARE_RETURN_DISPOSITIONS = [
    ("restock", "Restock to inventory"),
    ("scrap", "Scrap (do not restock)"),
    ("vendor_return", "Return to vendor"),
]


class WorkshopSpareRequest(models.Model):
    """Spare parts request for workshop execution."""

    _name = "workshop.spare.request"
    _description = "Workshop Spare Request"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "name desc"

    name = fields.Char(
        string="Request No.",
        required=True,
        copy=False,
        readonly=True,
        default="New",
        index=True,
    )
    job_order_id = fields.Many2one(
        comodel_name="workshop.job.order",
        string="Job Order",
        ondelete="cascade",
        index=True,
        tracking=True,
        help="Required for spare parts. Consumable requests are approved as a shared quantity and used later on a job order.",
    )
    work_order_id = fields.Many2one(
        comodel_name="workshop.work.order",
        string="Work Dispatch",
        domain="[('job_order_id', '=', job_order_id)]",
        ondelete="set null",
        index=True,
    )
    partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Customer",
        related="job_order_id.partner_id",
        store=True,
        readonly=True,
    )
    equipment_id = fields.Many2one(
        comodel_name="workshop.equipment",
        string="Vehicle / Machinery",
        related="job_order_id.equipment_id",
        store=True,
        readonly=True,
    )
    equipment_model = fields.Char(
        string="Model",
        related="equipment_id.model",
        store=True,
        readonly=True,
    )
    plate_number = fields.Char(
        string="Plate Number",
        related="equipment_id.plate_number",
        store=True,
        readonly=True,
    )
    request_type = fields.Selection(
        selection=[
            ("spare", "Spare Part"),
            ("consumable", "Consumable"),
        ],
        string="Request Type",
        required=True,
        default="spare",
        index=True,
        tracking=True,
    )
    line_ids = fields.One2many(
        comodel_name="workshop.spare.request.line",
        inverse_name="spare_request_id",
        string="Requested Items",
    )
    state = fields.Selection(
        selection=[
            ("draft", "Draft"),
            ("submitted", "Submitted"),
            ("manager_approved", "Manager Approved"),
            ("waiting_purchase", "Waiting Purchase"),
            ("store_approved", "Store Approved"),
            ("issued", "Issued"),
            ("return_flagged", "Return Flagged"),
            ("partially_returned", "Partially Returned"),
            ("rejected", "Rejected"),
        ],
        string="Status",
        default="draft",
        required=True,
        tracking=True,
        copy=False,
    )
    picking_id = fields.Many2one(
        comodel_name="stock.picking",
        string="Inventory Issue / Picking",
        readonly=True,
        copy=False,
    )
    return_picking_id = fields.Many2one(
        comodel_name="stock.picking",
        string="Return Picking",
        readonly=True,
        copy=False,
    )
    purchase_order_id = fields.Many2one(
        comodel_name="purchase.order",
        string="Purchase Requisition / RFQ",
        readonly=True,
        copy=False,
    )
    has_shortage = fields.Boolean(
        string="Has Stock Shortage",
        compute="_compute_has_shortage",
        store=True,
    )
    requested_by = fields.Many2one(
        comodel_name="res.users",
        string="Requested By",
        default=lambda self: self.env.user,
        required=True,
    )
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    notes = fields.Text(string="Notes")
    origin_request_id = fields.Many2one(
        comodel_name="workshop.spare.request",
        string="Replaces Request",
        ondelete="set null",
        copy=False,
        help="Set when this request was created to replace non-fitting or defective parts.",
    )
    replacement_request_ids = fields.One2many(
        comodel_name="workshop.spare.request",
        inverse_name="origin_request_id",
        string="Replacement Requests",
    )
    return_ids = fields.One2many(
        comodel_name="workshop.spare.return",
        inverse_name="spare_request_id",
        string="Reverse Logistics",
        copy=False,
    )
    flagged_return_count = fields.Integer(
        compute="_compute_flagged_return_count",
    )

    def _stocked_lines(self):
        """Lines whose product tracks inventory. Consumables skip the warehouse."""
        self.ensure_one()
        return self.line_ids.filtered(lambda line: line.product_id.is_storable)

    def _short_stocked_lines(self):
        self.ensure_one()
        return self._stocked_lines().filtered(
            lambda line: float_compare(
                line.qty_available, line.qty_requested, precision_digits=2
            ) < 0
        )

    @api.depends("line_ids.qty_available", "line_ids.qty_requested", "line_ids.is_storable")
    def _compute_has_shortage(self):
        for rec in self:
            rec.has_shortage = any(
                line.is_storable
                and float_compare(line.qty_available, line.qty_requested, precision_digits=2) < 0
                for line in rec.line_ids
            )

    @api.depends("return_ids.state")
    def _compute_flagged_return_count(self):
        for rec in self:
            rec.flagged_return_count = len(rec.return_ids.filtered(lambda r: r.state == "flagged"))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "New") == "New":
                code = (
                    "workshop.consumable.request"
                    if vals.get("request_type") == "consumable"
                    else "workshop.spare.part.request"
                )
                vals["name"] = self.env["ir.sequence"].next_by_code(code) or "New"
        return super().create(vals_list)

    def _workshop_store_notify_users(self):
        """Users who should be alerted when a spare request is submitted."""
        store_group = self.env.ref(
            "workshop_management.group_workshop_store", raise_if_not_found=False
        )
        users = store_group.all_user_ids if store_group else self.env["res.users"]
        if not users:
            stock_group = self.env.ref("stock.group_stock_user", raise_if_not_found=False)
            if stock_group:
                users = stock_group.all_user_ids
        return users.filtered(lambda u: u.active and not u.share)

    @api.constrains("job_order_id", "request_type")
    def _check_job_order_required_for_spares(self):
        for rec in self:
            if rec.request_type != "consumable" and not rec.job_order_id:
                raise UserError(_("Spare part requests require a job order."))

    def action_submit(self):
        for rec in self:
            if not rec.line_ids:
                raise UserError(_("Please add at least one spare part line."))
            rec.write({"state": "submitted"})
            if (
                rec.request_type != "consumable"
                and rec.job_order_id
                and rec.job_order_id.state in ("approved", "assigned", "in_progress")
            ):
                rec.job_order_id.write({"state": "waiting_parts"})

            if rec.request_type == "consumable":
                notify_users = rec._workshop_store_notify_users()[:20]
                summary = _("Approve consumable request %s") % rec.name
                body = _(
                    "Consumable request <b>%s</b> was submitted. "
                    "Set the approved quantity and approve it for use on job orders."
                ) % rec.name
            else:
                notify_users = rec._requester_manager_users()[:20]
                summary = _("Approve spare request %s") % rec.name
                manager = rec._requester_manager_employee()
                body = _(
                    "Spare part request <b>%(req)s</b> for Job Order <b>%(job)s</b> "
                    "is waiting for approval by %(manager)s, the requester's manager."
                ) % {
                    "req": rec.name,
                    "job": rec.job_order_id.display_name,
                    "manager": manager.name if manager else _("the requester's manager"),
                }

            partner_ids = []
            for user in notify_users:
                rec.activity_schedule(
                    "mail.mail_activity_data_todo",
                    user_id=user.id,
                    summary=summary,
                    note=body,
                )
                if user.partner_id:
                    partner_ids.append(user.partner_id.id)

            if partner_ids:
                rec.message_post(
                    body=body,
                    partner_ids=partner_ids,
                    subtype_xmlid="mail.mt_comment",
                    message_type="notification",
                )
            else:
                rec.message_post(body=body)

    def _requester_employee(self):
        self.ensure_one()
        if not self.requested_by:
            return self.env["hr.employee"]
        return self.env["hr.employee"].search(
            [("user_id", "=", self.requested_by.id)], limit=1
        )

    def _requester_manager_employee(self):
        self.ensure_one()
        return self._requester_employee().parent_id

    def _requester_manager_users(self):
        self.ensure_one()
        manager = self._requester_manager_employee()
        return manager.user_id if manager and manager.user_id else self.env["res.users"]

    def _store_manager_employee(self):
        department = self.env["hr.department"].search(
            [("name", "ilike", "store")], limit=1
        )
        if not department:
            department = self.env["hr.department"].search(
                [("name", "ilike", "inventory")], limit=1
            )
        return department.manager_id if department else self.env["hr.employee"]

    def _store_manager_users(self):
        manager = self._store_manager_employee()
        return manager.user_id if manager and manager.user_id else self.env["res.users"]

    def _check_requester_manager(self):
        self.ensure_one()
        if self.env.user.has_group("workshop_management.group_workshop_manager"):
            return
        manager = self._requester_manager_employee()
        if not manager or not manager.user_id:
            raise UserError(_(
                "Set a manager with a login on %s before this spare request can be approved."
            ) % (self._requester_employee().name or self.requested_by.name))
        if manager.user_id != self.env.user:
            raise UserError(_(
                "Only %s, the requester's manager, can give the first approval."
            ) % manager.name)

    def _check_store_manager(self):
        self.ensure_one()
        if self.env.user.has_group("workshop_management.group_workshop_manager"):
            return
        manager = self._store_manager_employee()
        if not manager or not manager.user_id:
            raise UserError(_(
                "Set a manager with a login on the Store department before the second approval."
            ))
        if manager.user_id != self.env.user:
            raise UserError(_(
                "Only %s, the store manager, can give the second approval."
            ) % manager.name)

    def action_manager_approve(self):
        """First approval: the manager of the person who requested the parts."""
        for rec in self:
            if rec.request_type == "consumable" or rec.state != "submitted":
                continue
            rec._check_requester_manager()
            rec.write({"state": "manager_approved"})
            rec.activity_ids.action_feedback(feedback=_("Approved by the requester's manager"))
            summary = _("Store approval for %s") % rec.name
            body = _(
                "Spare part request <b>%(req)s</b> was approved by the requester's manager. "
                "%(manager)s, the store manager, must approve it before it can be issued."
            ) % {
                "req": rec.name,
                "manager": rec._store_manager_employee().name or _("The store manager"),
            }
            for user in rec._store_manager_users()[:20]:
                rec.activity_schedule(
                    "mail.mail_activity_data_todo",
                    user_id=user.id,
                    summary=summary,
                    note=body,
                )
            rec.message_post(body=body)

    def action_store_approve(self):
        """Second approval for spare parts, or the only approval for consumables."""
        for rec in self:
            if rec.request_type == "consumable":
                if not rec.line_ids:
                    raise UserError(_("Add at least one consumable line before approving."))
                for line in rec.line_ids:
                    if float_compare(line.qty_approved, 0.0, precision_digits=2) <= 0:
                        line.qty_approved = line.qty_requested
                    if float_compare(line.qty_approved, line.qty_used, precision_digits=2) < 0:
                        raise UserError(_(
                            "Approved quantity of %s cannot be less than the quantity already used on jobs."
                        ) % line.product_id.display_name)
                rec.write({"state": "store_approved"})
                rec.message_post(body=_(
                    "Consumable request approved. Job orders can use the approved quantity."
                ))
                rec.activity_ids.action_feedback(feedback=_("Processed by store"))
                continue
            if rec.state != "manager_approved":
                raise UserError(_(
                    "The requester's manager must approve %s before the store manager can approve it."
                ) % rec.name)
            rec._check_store_manager()
            rec.line_ids._refresh_availability()
            if rec._short_stocked_lines():
                po = rec._create_purchase_requisition()
                rec.write({
                    "state": "waiting_purchase",
                    "purchase_order_id": po.id if po else False,
                })
                rec.message_post(body=_(
                    "Stock shortage detected. Purchase RFQ %s created."
                ) % (po.name if po else _("(failed)")))
            else:
                rec.write({"state": "store_approved"})
                if rec._stocked_lines():
                    rec._create_stock_picking()
                else:
                    rec.message_post(body=_(
                        "Consumable request approved. Confirm Issue to put the quantities on the sales order."
                    ))
            rec.activity_ids.action_feedback(feedback=_("Processed by store"))

    def action_confirm_after_purchase(self):
        """After PO receipt, approve and create issue picking for available qty."""
        for rec in self:
            if rec.state != "waiting_purchase":
                continue
            rec.line_ids._refresh_availability()
            still_short = rec._short_stocked_lines()
            if still_short:
                raise UserError(_(
                    "Stock still insufficient for: %s"
                ) % ", ".join(still_short.mapped("product_id.display_name")))
            rec.write({"state": "store_approved"})
            if rec._stocked_lines():
                rec._create_stock_picking()

    def action_issue(self):
        """Validate the stock picking for tracked parts, then bill every issued line."""
        consumables = self.filtered(lambda rec: rec.request_type == "consumable")
        if consumables:
            raise UserError(_(
                "Consumables are used from the job order. "
                "Approving the request makes the quantity available."
            ))
        for rec in self:
            stocked = rec._stocked_lines()
            picking = rec.sudo().picking_id
            if stocked and not picking:
                raise UserError(_("No stock picking linked to this request."))
            if picking:
                rec._workshop_validate_picking(picking)
            for line in rec.line_ids:
                line.qty_issued = line.qty_requested
            rec.write({"state": "issued"})
            rec._maybe_resume_job_order()
            rec._sync_job_parts_to_sale_order()

    def action_open_flag_return_wizard(self):
        """Technician flags unused, non-fitting, or defective issued parts."""
        self.ensure_one()
        if self.state not in ("issued", "return_flagged", "partially_returned"):
            raise UserError(_("Parts must be issued before they can be flagged for return."))
        stocked = self.line_ids.filtered(lambda line: line.product_id.is_storable)
        if not any(
            float_compare(line._qty_remaining_on_job(), 0.0, precision_digits=2) > 0
            for line in stocked
        ):
            raise UserError(_(
                "No tracked spare parts remain to flag. "
                "Consumables stay on the job and on the sales order."
            ))
        return {
            "type": "ir.actions.act_window",
            "name": _("Flag Parts for Return"),
            "res_model": "workshop.spare.return.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_spare_request_id": self.id},
        }

    def action_flag_returns(self, line_vals_list):
        """Create flagged reverse-logistics lines from technician input."""
        self.ensure_one()
        created = self.env["workshop.spare.return"]
        for vals in line_vals_list:
            qty = vals.get("qty") or 0.0
            spare_line = self.env["workshop.spare.request.line"].browse(vals["spare_line_id"])
            if spare_line.spare_request_id != self:
                raise UserError(_("Return line does not belong to this spare request."))
            remaining = spare_line._qty_remaining_on_job()
            if float_compare(qty, 0.0, precision_digits=2) <= 0:
                continue
            if float_compare(qty, remaining, precision_digits=2) > 0:
                raise UserError(_(
                    "Cannot flag %.2f of %s: only %.2f remain on the job."
                ) % (qty, spare_line.product_id.display_name, remaining))
            reason = vals.get("reason") or "unused"
            created |= self.env["workshop.spare.return"].create({
                "spare_request_id": self.id,
                "spare_line_id": spare_line.id,
                "qty": qty,
                "reason": reason,
                "disposition": vals.get("disposition") or self.env["workshop.spare.return"]._default_disposition(reason),
                "request_replacement": vals.get("request_replacement", reason in ("wrong_fit", "defective")),
                "notes": vals.get("notes") or False,
                "flagged_by_id": self.env.user.id,
            })
        if not created:
            raise UserError(_("Enter a quantity to return on at least one line."))
        self.write({"state": "return_flagged"})
        self._notify_store_returns(created)
        return created

    def action_return_unused(self):
        """Open a confirmation dialog before restocking leftover issued parts."""
        self.ensure_one()
        if self.state not in ("issued", "return_flagged", "partially_returned"):
            raise UserError(_("Returns are only allowed after parts have been issued."))
        stocked = self.line_ids.filtered(lambda line: line.product_id.is_storable)
        if not any(
            float_compare(line._qty_remaining_on_job(), 0.0, precision_digits=2) > 0
            for line in stocked
        ):
            raise UserError(_(
                "No tracked spare parts remain to return. "
                "Consumables stay on the job and on the sales order."
            ))
        return {
            "type": "ir.actions.act_window",
            "name": _("Return Unused Parts"),
            "res_model": "workshop.spare.return.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_spare_request_id": self.id,
                "default_return_mode": "unused",
            },
        }

    def action_process_flagged_returns(self):
        """Store processes flagged lines: restock, scrap, vendor return, replacement."""
        for rec in self:
            pending = rec.return_ids.filtered(lambda r: r.state == "flagged")
            if not pending:
                raise UserError(_("No flagged returns waiting for store processing."))
            rec._process_specific_returns(pending)

    def _process_specific_returns(self, returns):
        """Restock, scrap, or vendor-return the given flagged lines, then fix the sales order."""
        self.ensure_one()
        returns = returns.filtered(lambda r: r.state == "flagged" and r.spare_request_id == self)
        if not returns:
            raise UserError(_("No flagged returns waiting for store processing."))
        self._process_returns(returns.filtered(lambda r: r.disposition == "restock"), "restock")
        self._process_returns(returns.filtered(lambda r: r.disposition == "scrap"), "scrap")
        self._process_returns(returns.filtered(lambda r: r.disposition == "vendor_return"), "vendor_return")
        self._create_replacement_request(returns.filtered(
            lambda r: r.state == "done" and r.request_replacement
        ))
        self.activity_ids.filtered(
            lambda a: a.summary and "return" in (a.summary or "").lower()
        ).action_feedback(feedback=_("Returns processed"))
        self._sync_state_after_returns()
        self._sync_job_parts_to_sale_order()

    def _process_returns(self, returns, disposition):
        self.ensure_one()
        if not returns:
            return self.env["stock.picking"]
        dest = self._disposition_location(disposition)
        picking = self.env["stock.picking"]
        if dest and self.picking_id:
            picking = self._create_disposition_picking(returns, dest, disposition)
            self._workshop_validate_picking(picking)
            if disposition == "restock" and not self.return_picking_id:
                self.return_picking_id = picking.id
        for ret in returns:
            ret.spare_line_id.qty_returned += ret.qty
            vals = {
                "state": "done",
                "processed_by_id": self.env.user.id,
                "disposition": disposition,
            }
            if picking:
                vals["picking_id"] = picking.id
            ret.write(vals)
        return picking

    def _create_replacement_request(self, returns):
        self.ensure_one()
        if not returns:
            return self.env["workshop.spare.request"]
        products = {}
        for ret in returns:
            products.setdefault(ret.spare_line_id.product_id.id, {
                "product_id": ret.spare_line_id.product_id.id,
                "qty_requested": 0.0,
                "unit_price": ret.spare_line_id.unit_price,
                "unit_cost": ret.spare_line_id.unit_cost,
            })
            products[ret.spare_line_id.product_id.id]["qty_requested"] += ret.qty
        replacement = self.create({
            "job_order_id": self.job_order_id.id,
            "work_order_id": self.work_order_id.id if self.work_order_id else False,
            "request_type": self.request_type,
            "origin_request_id": self.id,
            "notes": _("Replacement for %s (%s).") % (
                self.name,
                ", ".join(sorted(set(returns.mapped("reason")))),
            ),
            "line_ids": [(0, 0, vals) for vals in products.values()],
        })
        returns.write({"replacement_request_id": replacement.id})
        replacement.action_submit()
        self.message_post(body=_(
            "Replacement spare request %s created for non-fitting / defective parts."
        ) % replacement.name)
        return replacement

    def _notify_store_returns(self, returns):
        self.ensure_one()
        notify_users = self._workshop_store_notify_users()[:20]
        summary = _("Process part returns %s") % self.name
        reasons = ", ".join(sorted({
            dict(SPARE_RETURN_REASONS).get(r.reason, r.reason) for r in returns
        }))
        body = _(
            "Technician <b>%(user)s</b> flagged parts on <b>%(req)s</b> "
            "(%(reasons)s). Please inspect and process restock / scrap / vendor return."
        ) % {
            "user": self.env.user.display_name,
            "req": self.name,
            "reasons": reasons,
        }
        for user in notify_users:
            self.activity_schedule(
                "mail.mail_activity_data_todo",
                user_id=user.id,
                summary=summary,
                note=body,
            )
        self.message_post(body=body)

    def _sync_state_after_returns(self):
        self.ensure_one()
        if self.return_ids.filtered(lambda r: r.state == "flagged"):
            self.state = "return_flagged"
            return
        if any(
            float_compare(line.qty_returned, 0.0, precision_digits=2) > 0
            for line in self.line_ids
        ):
            self.state = "partially_returned"
        else:
            self.state = "issued"

    def _disposition_location(self, disposition):
        self.ensure_one()
        Location = self._inventory_env()["stock.location"]
        company_domain = [("company_id", "in", [self.company_id.id, False])]
        if disposition == "restock":
            if self.sudo().picking_id:
                return self.sudo().picking_id.location_id
            return Location.search(
                [("usage", "=", "internal")] + company_domain, limit=1
            )
        if disposition == "scrap":
            return Location.search(
                [("usage", "=", "inventory")] + company_domain, limit=1
            )
        if disposition == "vendor_return":
            loc = Location.search(
                [("usage", "=", "supplier")] + company_domain, limit=1
            )
            return loc or Location.search(
                [("usage", "=", "inventory")] + company_domain, limit=1
            )
        return Location.browse()

    def _create_disposition_picking(self, returns, dest, disposition):
        self.ensure_one()
        src = self.sudo().picking_id.location_dest_id
        picking_type = self._get_issue_picking_type()
        if not picking_type or not src or not dest:
            return self._inventory_env()["stock.picking"]
        origin_label = {
            "restock": _("Restock %s"),
            "scrap": _("Scrap %s"),
            "vendor_return": _("Vendor return %s"),
        }.get(disposition, _("Return %s"))
        picking = self._inventory_env()["stock.picking"].create({
            "picking_type_id": picking_type.id,
            "location_id": src.id,
            "location_dest_id": dest.id,
            "origin": origin_label % self.name,
            "job_order_id": self.job_order_id.id,
            "company_id": self.company_id.id,
        })
        for ret in returns:
            self._inventory_env()["stock.move"].create({
                "product_id": ret.spare_line_id.product_id.id,
                "product_uom_qty": ret.qty,
                "product_uom": ret.spare_line_id.product_uom_id.id,
                "location_id": src.id,
                "location_dest_id": dest.id,
                "picking_id": picking.id,
                "company_id": self.company_id.id,
            })
        return picking

    def _workshop_validate_picking(self, picking):
        if not picking:
            return picking
        picking = picking.sudo()
        if picking.state == "draft":
            picking.action_confirm()
        if picking.state == "confirmed":
            picking.action_assign()
        if picking.state not in ("done", "cancel"):
            for move in picking.move_ids:
                move.quantity = move.product_uom_qty
            result = picking.button_validate()
            if isinstance(result, dict) and result.get("res_model"):
                wizard = self.env[result["res_model"]].with_context(
                    **result.get("context", {})
                ).create({})
                if hasattr(wizard, "process"):
                    wizard.process()
                elif hasattr(wizard, "button_validate"):
                    wizard.button_validate()
        if picking.state != "done":
            raise UserError(_(
                "Could not validate picking %s. Check stock quantities and try again."
            ) % picking.name)
        return picking

    def action_reject(self):
        for rec in self:
            used = rec.line_ids.filtered(
                lambda line: float_compare(line.qty_used, 0.0, precision_digits=2) > 0
            )
            if used:
                raise UserError(_(
                    "Cannot reject %s because jobs have already used its approved quantity."
                ) % rec.display_name)
        self.write({"state": "rejected"})
        for rec in self:
            rec._maybe_resume_job_order()

    def _maybe_resume_job_order(self):
        for rec in self:
            jo = rec.job_order_id
            if jo.state != "waiting_parts":
                continue
            pending = jo.spare_request_ids.filtered(
                lambda s: s.request_type != "consumable" and s.state in (
                    "submitted", "manager_approved", "store_approved", "waiting_purchase", "return_flagged"
                )
            )
            if not pending:
                jo.write({"state": "in_progress"})

    def _inventory_env(self):
        """Store users update stock, purchasing, and the sales order without those app rights."""
        return self.env(su=True)

    def _sync_job_parts_to_sale_order(self):
        """Put net issued spare quantities on the job's sales order so they can be invoiced."""
        for job in self.mapped("job_order_id"):
            requests = self.filtered(lambda r: r.job_order_id == job)
            so = job.sudo().sale_order_id
            if not so or so.state == "cancel":
                requests.message_post(body=_(
                    "Issued parts were not added to a sales order because job %s "
                    "has no open sales order."
                ) % job.display_name)
                continue
            notes = requests._sync_one_job_parts(job, so)
            if notes:
                body = Markup("<br/>").join(escape(note) for note in notes)
            else:
                body = _(
                    "Issued quantities are already on sales order %s."
                ) % so.display_name
            requests.message_post(body=body)
            so.sudo().message_post(body=body)

    def _sync_one_job_parts(self, job, so):
        """Align quotation lines and spare-issued lines with what is still on the job.

        A product already quoted is not added again. Only the issued quantity
        above that quote is added. Returns reduce the invoiceable quantity to
        what remains on the job.
        """
        issued_lines = job.spare_request_ids.line_ids.filtered(
            lambda line: line.product_id
            and float_compare(line.qty_issued, 0.0, precision_digits=2) > 0
        )
        if not issued_lines:
            return []
        so = so.sudo()
        was_locked = bool(so.locked)
        if was_locked:
            so.locked = False
        notes = []
        try:
            for product in issued_lines.product_id:
                product_lines = issued_lines.filtered(
                    lambda line: line.product_id == product
                ).sorted("id")
                notes.extend(self._sync_product_qty_to_sale_order(so, product, product_lines))
        finally:
            if was_locked:
                so.locked = True
        return notes

    def _sync_product_qty_to_sale_order(self, so, product, spare_lines):
        quote_lines = so.order_line.filtered(
            lambda line: not line.display_type
            and line.product_id == product
            and not line.workshop_spare_line_id
        )
        quote_qty = sum(quote_lines.mapped("product_uom_qty"))
        total_net = 0.0
        total_returned = 0.0
        nets = []
        for line in spare_lines:
            net = max((line.qty_issued or 0.0) - (line.qty_returned or 0.0), 0.0)
            nets.append((line, net))
            total_net += net
            total_returned += line.qty_returned or 0.0

        notes = []
        if float_compare(total_returned, 0.0, precision_digits=2) > 0 and float_compare(quote_qty, total_net, precision_digits=2) > 0:
            reduced = self._reduce_quote_lines(quote_lines, total_net)
            if reduced:
                notes.append(_(
                    "%(product)s quotation quantity reduced to %(qty)s after unused or returned parts."
                ) % {"product": product.display_name, "qty": total_net})
            quote_qty = sum(
                so.order_line.filtered(
                    lambda line: not line.display_type
                    and line.product_id == product
                    and not line.workshop_spare_line_id
                ).mapped("product_uom_qty")
            )

        pool = quote_qty
        for line, net in nets:
            covered = min(pool, net)
            pool -= covered
            extra = net - covered
            note = self._upsert_spare_sale_line(so, line, extra)
            if note:
                notes.append(note)
        return notes

    def _reduce_quote_lines(self, quote_lines, target_qty):
        current = sum(quote_lines.mapped("product_uom_qty"))
        if float_compare(current, target_qty, precision_digits=2) <= 0:
            return False
        reduce_by = current - target_qty
        changed = False
        for line in reversed(quote_lines):
            if float_compare(reduce_by, 0.0, precision_digits=2) <= 0:
                break
            invoiced = line.qty_invoiced or 0.0
            reducible = max(line.product_uom_qty - invoiced, 0.0)
            cut = min(reducible, reduce_by)
            if float_compare(cut, 0.0, precision_digits=2) <= 0:
                continue
            new_qty = line.product_uom_qty - cut
            if float_compare(new_qty, 0.0, precision_digits=2) <= 0 and float_compare(invoiced, 0.0, precision_digits=2) <= 0:
                line.unlink()
            else:
                line.write({"product_uom_qty": new_qty})
            reduce_by -= cut
            changed = True
        return changed

    def _upsert_spare_sale_line(self, so, spare_line, qty):
        linked = so.order_line.filtered(
            lambda line: line.workshop_spare_line_id == spare_line
        )[:1]
        if float_compare(qty, 0.0, precision_digits=2) <= 0:
            if linked and float_compare(linked.qty_invoiced or 0.0, 0.0, precision_digits=2) <= 0:
                linked.unlink()
            elif linked and float_compare(linked.product_uom_qty, linked.qty_invoiced, precision_digits=2) > 0:
                linked.write({"product_uom_qty": linked.qty_invoiced})
            return False

        quote = so.order_line.filtered(
            lambda line: not line.display_type
            and line.product_id == spare_line.product_id
            and not line.workshop_spare_line_id
        )[:1]
        price = quote.price_unit if quote else (spare_line.unit_price or spare_line.product_id.list_price)
        name = _("%(product)s (issued %(request)s)") % {
            "product": spare_line.product_id.display_name,
            "request": spare_line.spare_request_id.name,
        }
        vals = {
            "name": name,
            "product_uom_qty": qty,
            "price_unit": price,
            "workshop_coverage": "billable",
            "discount": 0.0,
        }
        if linked:
            vals["product_uom_qty"] = max(qty, linked.qty_invoiced or 0.0)
            linked.write(vals)
            return _("%(product)s on %(order)s updated to %(qty)s.") % {
                "product": spare_line.product_id.display_name,
                "order": so.display_name,
                "qty": vals["product_uom_qty"],
            }
        self._inventory_env()["sale.order.line"].create({
            **vals,
            "order_id": so.id,
            "product_id": spare_line.product_id.id,
            "product_uom_id": spare_line.product_uom_id.id,
            "workshop_spare_line_id": spare_line.id,
        })
        return _("%(product)s quantity %(qty)s added to %(order)s for invoicing.") % {
            "product": spare_line.product_id.display_name,
            "qty": qty,
            "order": so.display_name,
        }

    def _get_issue_picking_type(self):
        self.ensure_one()
        PickingType = self._inventory_env()["stock.picking.type"]
        picking_type = PickingType.search([
            ("code", "=", "internal"),
            ("company_id", "=", self.company_id.id),
        ], limit=1)
        if not picking_type:
            picking_type = PickingType.search([
                ("code", "=", "outgoing"),
                ("company_id", "=", self.company_id.id),
            ], limit=1)
        return picking_type

    def _create_stock_picking(self):
        """Create stock picking to issue spare parts to the job."""
        self.ensure_one()
        if self.picking_id:
            return self.picking_id
        if not self._stocked_lines():
            return self.env["stock.picking"]

        picking_type = self._get_issue_picking_type()
        if not picking_type:
            raise UserError(_("No internal/outgoing picking type configured for this company."))

        location_src = picking_type.default_location_src_id
        location_dest = picking_type.default_location_dest_id
        if not location_src:
            location_src = self._inventory_env()["stock.location"].search([
                ("usage", "=", "internal"),
                ("company_id", "in", [self.company_id.id, False]),
            ], limit=1)
        if not location_dest:
            location_dest = self._inventory_env()["stock.location"].search([
                ("usage", "=", "production"),
                ("company_id", "in", [self.company_id.id, False]),
            ], limit=1) or location_src

        picking = self._inventory_env()["stock.picking"].create({
            "picking_type_id": picking_type.id,
            "location_id": location_src.id,
            "location_dest_id": location_dest.id,
            "origin": f"{self.name} ({self.job_order_id.name})",
            "job_order_id": self.job_order_id.id,
            "company_id": self.company_id.id,
        })

        for line in self._stocked_lines():
            cost = line.product_id.sudo().standard_price or line.unit_price
            self._inventory_env()["stock.move"].create({
                "product_id": line.product_id.id,
                "product_uom_qty": line.qty_requested,
                "product_uom": line.product_uom_id.id,
                "location_id": location_src.id,
                "location_dest_id": location_dest.id,
                "picking_id": picking.id,
                "price_unit": cost,
                "company_id": self.company_id.id,
            })
            line.unit_cost = cost

        self.picking_id = picking.id
        return picking

    def _create_return_picking(self, lines):
        self.ensure_one()
        issued = self.sudo().picking_id
        if not issued:
            raise UserError(_("No original issue picking to return against."))
        src = issued.location_dest_id
        dest = issued.location_id
        picking_type = self._get_issue_picking_type()
        picking = self._inventory_env()["stock.picking"].create({
            "picking_type_id": picking_type.id,
            "location_id": src.id,
            "location_dest_id": dest.id,
            "origin": _("Return %s") % self.name,
            "job_order_id": self.job_order_id.id,
            "company_id": self.company_id.id,
        })
        for line in lines:
            qty = line.qty_issued - line.qty_returned
            if qty <= 0:
                continue
            self._inventory_env()["stock.move"].create({
                "product_id": line.product_id.id,
                "product_uom_qty": qty,
                "product_uom": line.product_uom_id.id,
                "location_id": src.id,
                "location_dest_id": dest.id,
                "picking_id": picking.id,
                "company_id": self.company_id.id,
            })
        return picking

    def _create_purchase_requisition(self):
        """Create RFQ for shortage quantities."""
        self.ensure_one()
        short_lines = self._short_stocked_lines()
        if not short_lines:
            return False

        # Prefer product seller; otherwise placeholder vendor
        partner = False
        for line in short_lines:
            seller = line.product_id.sudo().seller_ids[:1]
            if seller:
                partner = seller.partner_id
                break
        if not partner:
            partner = self._inventory_env()["res.partner"].search([("supplier_rank", ">", 0)], limit=1)
        if not partner:
            partner = self._inventory_env()["res.partner"].create({
                "name": _("Workshop Parts Supplier"),
                "supplier_rank": 1,
            })

        po = self._inventory_env()["purchase.order"].create({
            "partner_id": partner.id,
            "origin": f"{self.name} / {self.job_order_id.name}",
            "job_order_id": self.job_order_id.id,
            "company_id": self.company_id.id,
        })
        for line in short_lines:
            qty = line.qty_requested - max(line.qty_available, 0.0)
            if qty <= 0:
                continue
            self._inventory_env()["purchase.order.line"].create({
                "order_id": po.id,
                "product_id": line.product_id.id,
                "name": line.product_id.display_name,
                "product_qty": qty,
                "product_uom_id": line.product_uom_id.id,
                "price_unit": line.product_id.sudo().standard_price or line.unit_price,
                "date_planned": fields.Datetime.now(),
            })
        return po


class WorkshopSpareRequestLine(models.Model):
    """Individual product line in a spare request."""

    _name = "workshop.spare.request.line"
    _description = "Workshop Spare Request Line"

    spare_request_id = fields.Many2one(
        comodel_name="workshop.spare.request",
        string="Spare Request",
        required=True,
        ondelete="cascade",
    )
    product_id = fields.Many2one(
        comodel_name="product.product",
        string="Product / Spare Part",
        required=True,
        domain="[('type', '=', 'consu')]",
    )
    is_storable = fields.Boolean(
        related="product_id.is_storable",
        string="Tracked in Inventory",
        store=True,
    )
    request_type = fields.Selection(
        related="spare_request_id.request_type",
        store=True,
    )
    qty_requested = fields.Float(
        string="Requested Qty",
        default=1.0,
        required=True,
    )
    qty_issued = fields.Float(
        string="Issued Qty",
        default=0.0,
    )
    qty_approved = fields.Float(
        string="Approved Qty",
        default=0.0,
        help="Quantity the store released for use on job orders.",
    )
    allocation_ids = fields.One2many(
        comodel_name="workshop.consumable.usage.allocation",
        inverse_name="spare_line_id",
        string="Job Usage",
    )
    qty_used = fields.Float(
        string="Used Qty",
        compute="_compute_consumable_balance",
        store=True,
    )
    qty_pool_remaining = fields.Float(
        string="Available Qty",
        compute="_compute_consumable_balance",
        store=True,
    )
    qty_returned = fields.Float(
        string="Returned Qty",
        default=0.0,
    )
    return_ids = fields.One2many(
        comodel_name="workshop.spare.return",
        inverse_name="spare_line_id",
        string="Returns",
    )
    qty_flagged = fields.Float(
        string="Flagged Qty",
        compute="_compute_return_qtys",
    )
    qty_remaining = fields.Float(
        string="Remaining on Job",
        compute="_compute_return_qtys",
    )
    qty_available = fields.Float(
        string="Available Qty",
        compute="_compute_qty_available",
        store=True,
    )
    product_uom_id = fields.Many2one(
        comodel_name="uom.uom",
        string="Unit of Measure",
        related="product_id.uom_id",
        readonly=True,
    )
    unit_price = fields.Float(
        string="Sales Price",
        related="product_id.list_price",
        readonly=False,
        store=True,
    )
    unit_cost = fields.Float(
        string="Unit Cost",
        help="Cost used for job costing (defaults to product standard price).",
    )
    currency_id = fields.Many2one(
        comodel_name="res.currency",
        related="spare_request_id.company_id.currency_id",
        readonly=True,
    )
    total_price = fields.Monetary(
        string="Sales Subtotal",
        compute="_compute_totals",
        store=True,
    )
    cost_subtotal = fields.Monetary(
        string="Cost Subtotal (Issued − Returned)",
        compute="_compute_totals",
        store=True,
    )

    @api.depends("qty_approved", "allocation_ids.qty")
    def _compute_consumable_balance(self):
        for line in self:
            used = sum(line.allocation_ids.mapped("qty"))
            line.qty_used = used
            line.qty_pool_remaining = max((line.qty_approved or 0.0) - used, 0.0)

    @api.constrains("qty_approved", "qty_used")
    def _check_approved_covers_used(self):
        for line in self:
            if float_compare(line.qty_approved, line.qty_used, precision_digits=2) < 0:
                raise UserError(_(
                    "Approved quantity of %s cannot be less than the quantity already used on jobs."
                ) % (line.product_id.display_name or _("this product")))

    @api.depends("product_id", "spare_request_id.company_id")
    def _compute_qty_available(self):
        for line in self:
            if line.product_id:
                line.qty_available = line.product_id.sudo().with_company(
                    line.spare_request_id.company_id
                ).qty_available
            else:
                line.qty_available = 0.0

    def _refresh_availability(self):
        for line in self:
            if line.product_id:
                line.qty_available = line.product_id.sudo().with_company(
                    line.spare_request_id.company_id
                ).qty_available

    @api.depends("qty_issued", "qty_returned", "return_ids.qty", "return_ids.state")
    def _compute_return_qtys(self):
        for line in self:
            flagged = sum(
                line.return_ids.filtered(lambda r: r.state == "flagged").mapped("qty")
            )
            line.qty_flagged = flagged
            line.qty_remaining = max(line.qty_issued - line.qty_returned - flagged, 0.0)

    def _qty_remaining_on_job(self):
        self.ensure_one()
        flagged = sum(
            self.return_ids.filtered(lambda r: r.state == "flagged").mapped("qty")
        )
        return max(self.qty_issued - self.qty_returned - flagged, 0.0)

    @api.depends("qty_requested", "unit_price", "qty_issued", "qty_returned", "unit_cost", "product_id")
    def _compute_totals(self):
        for line in self:
            line.total_price = line.qty_requested * line.unit_price
            cost = line.unit_cost or (line.product_id.standard_price if line.product_id else 0.0)
            net_qty = max(line.qty_issued - line.qty_returned, 0.0)
            # Before issue, estimate on requested qty for approval thresholds
            if line.spare_request_id.state in (
                "draft", "submitted", "manager_approved", "waiting_purchase", "store_approved"
            ):
                net_qty = line.qty_requested
            line.cost_subtotal = net_qty * cost

    @api.constrains("product_id", "spare_request_id")
    def _check_product_matches_request_type(self):
        for line in self:
            product = line.product_id
            if not product or not line.spare_request_id:
                continue
            if line.spare_request_id.request_type == "consumable" and product.is_storable:
                raise UserError(_(
                    "%s tracks inventory. Put it on a Spare Parts Request."
                ) % product.display_name)
            if line.spare_request_id.request_type != "consumable" and not product.is_storable:
                raise UserError(_(
                    "%s is a consumable. Put it on a Consumable Request."
                ) % product.display_name)

    @api.onchange("product_id")
    def _onchange_product_id(self):
        if self.product_id:
            self.unit_cost = self.product_id.standard_price
            self.unit_price = self.product_id.list_price


class WorkshopSpareReturn(models.Model):
    """Technician-flagged reverse logistics line for issued spare parts."""

    _name = "workshop.spare.return"
    _description = "Workshop Spare Part Return"
    _order = "id desc"

    spare_request_id = fields.Many2one(
        comodel_name="workshop.spare.request",
        string="Spare Request",
        required=True,
        ondelete="cascade",
        index=True,
    )
    spare_line_id = fields.Many2one(
        comodel_name="workshop.spare.request.line",
        string="Spare Line",
        required=True,
        ondelete="cascade",
        index=True,
    )
    product_id = fields.Many2one(
        related="spare_line_id.product_id",
        store=True,
        readonly=True,
    )
    qty = fields.Float(string="Quantity", required=True)
    reason = fields.Selection(
        selection=SPARE_RETURN_REASONS,
        string="Reason",
        required=True,
        default="unused",
        index=True,
    )
    disposition = fields.Selection(
        selection=SPARE_RETURN_DISPOSITIONS,
        string="Store Action",
        required=True,
        default="restock",
        help="Restock unused or mis-picked parts; scrap defective; send vendor returns to the supplier location.",
    )
    request_replacement = fields.Boolean(
        string="Request Replacement",
        help="Create a new spare request for the same quantity after store processes this return.",
    )
    notes = fields.Text(string="Notes")
    state = fields.Selection(
        selection=[
            ("flagged", "Flagged"),
            ("done", "Processed"),
            ("cancelled", "Cancelled"),
        ],
        string="Status",
        default="flagged",
        required=True,
        copy=False,
        index=True,
    )
    flagged_by_id = fields.Many2one(
        comodel_name="res.users",
        string="Flagged By",
        default=lambda self: self.env.user,
    )
    processed_by_id = fields.Many2one(
        comodel_name="res.users",
        string="Processed By",
        copy=False,
    )
    picking_id = fields.Many2one(
        comodel_name="stock.picking",
        string="Reverse Picking",
        copy=False,
        readonly=True,
    )
    replacement_request_id = fields.Many2one(
        comodel_name="workshop.spare.request",
        string="Replacement Request",
        copy=False,
        readonly=True,
    )
    company_id = fields.Many2one(
        related="spare_request_id.company_id",
        store=True,
        readonly=True,
    )

    @api.model
    def _default_disposition(self, reason):
        if reason == "defective":
            return "scrap"
        return "restock"

    @api.onchange("reason")
    def _onchange_reason(self):
        self.disposition = self._default_disposition(self.reason)
        self.request_replacement = self.reason in ("wrong_fit", "defective")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            reason = vals.get("reason") or "unused"
            if not vals.get("disposition"):
                vals["disposition"] = self._default_disposition(reason)
            if "request_replacement" not in vals:
                vals["request_replacement"] = reason in ("wrong_fit", "defective")
        return super().create(vals_list)

    def action_cancel(self):
        flagged = self.filtered(lambda r: r.state == "flagged")
        flagged.write({"state": "cancelled"})
        flagged.mapped("spare_request_id")._sync_state_after_returns()
        return True
