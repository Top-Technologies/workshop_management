# -*- coding: utf-8 -*-


def migrate(cr, version):
    """Give existing blank agreements a number and advance the sequence."""
    cr.execute(
        """
        SELECT id, COALESCE(prefix, ''), COALESCE(padding, 0), COALESCE(number_next, 1)
          FROM ir_sequence
         WHERE code = 'workshop.agreement'
         ORDER BY id
         LIMIT 1
        """
    )
    sequence = cr.fetchone()
    if not sequence:
        return
    sequence_id, prefix, padding, number_next = sequence
    cr.execute(
        """
        SELECT id
          FROM workshop_agreement
         WHERE name IS NULL OR btrim(name) = '' OR name = 'New'
         ORDER BY id
        """
    )
    agreement_ids = [row[0] for row in cr.fetchall()]
    number = number_next
    for agreement_id in agreement_ids:
        name = "%s%s" % (prefix, str(number).zfill(padding))
        cr.execute(
            "UPDATE workshop_agreement SET name = %s WHERE id = %s",
            (name, agreement_id),
        )
        number += 1
    if agreement_ids:
        cr.execute(
            "UPDATE ir_sequence SET number_next = %s WHERE id = %s",
            (number, sequence_id),
        )
