from uuid import uuid4

from psycopg.types.json import Jsonb


CORRECTION_SUMMARY = (
    "id, dataset_id, gauge_id, previous_offset_mm, corrected_offset_mm, note, state, "
    "recorded_by, confirmed_by, action_seq, created_at, confirmed_at"
)
IMPACT_SUMMARY = "id, correction_id, run_id, action_seq, outcome, gate_eligible, report, detail, created_at"
ORDER_SUMMARY = (
    "id, run_id, basin_id, street_segment, chainage_m, basin_profile, reference_basin_id, "
    "basis, planned_quantity, settled_quantity, settleable_quantity, state, pause_reason, "
    "last_correction_id, created_by, created_at, updated_at"
)
CONFIRMATION_SUMMARY = "id, order_id, quantity, note, confirmed_by, action_seq, created_at"


def next_action_seq(conn):
    return conn.execute("SELECT nextval('cleanout_action_seq') AS value").fetchone()["value"]


def insert_correction(conn, dataset_id, gauge_id, previous, corrected, note, actor_id):
    return conn.execute(
        f"""INSERT INTO calibration_corrections(
            id,dataset_id,gauge_id,previous_offset_mm,corrected_offset_mm,note,recorded_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING {CORRECTION_SUMMARY}""",
        (uuid4(), dataset_id, gauge_id, previous, corrected, note, actor_id),
    ).fetchone()


def retrieve_correction(conn, correction_id):
    return conn.execute(
        f"SELECT {CORRECTION_SUMMARY} FROM calibration_corrections WHERE id=%s", (correction_id,),
    ).fetchone()


def confirm_correction(conn, correction_id, actor_id, action_seq):
    """Move a pending correction to confirmed. A newer confirmation supersedes the older one."""
    row = conn.execute(
        f"""UPDATE calibration_corrections SET state='confirmed', confirmed_by=%s,
        confirmed_at=now(), action_seq=%s
        WHERE id=%s AND state='pending' RETURNING {CORRECTION_SUMMARY}""",
        (actor_id, action_seq, correction_id),
    ).fetchone()
    if row is None:
        return None
    conn.execute(
        """UPDATE calibration_corrections SET state='superseded'
        WHERE dataset_id=%s AND gauge_id=%s AND state='confirmed' AND action_seq<%s""",
        (row["dataset_id"], row["gauge_id"], action_seq),
    )
    return row


def active_pins(conn, dataset_id):
    """The newest confirmed corrected offset per gauge."""
    rows = conn.execute(
        """SELECT DISTINCT ON (gauge_id) gauge_id, corrected_offset_mm
        FROM calibration_corrections WHERE dataset_id=%s AND state='confirmed'
        ORDER BY gauge_id, action_seq DESC""", (dataset_id,),
    ).fetchall()
    return {row["gauge_id"]: float(row["corrected_offset_mm"]) for row in rows}


def insert_impact(conn, correction_id, run_id, action_seq, outcome, gate_eligible, report, detail):
    conn.execute(
        """INSERT INTO calibration_impacts(
            correction_id,run_id,action_seq,outcome,gate_eligible,report,detail)
        VALUES (%s,%s,%s,%s,%s,%s,%s)""",
        (correction_id, run_id, action_seq, outcome, gate_eligible,
         Jsonb(report) if report is not None else None, Jsonb(detail)),
    )


def latest_impact(conn, run_id):
    return conn.execute(
        """SELECT * FROM calibration_impacts WHERE run_id=%s
        ORDER BY action_seq DESC, id DESC LIMIT 1""", (run_id,),
    ).fetchone()


def insert_order(conn, run_id, record, basis, planned, actor_id):
    return conn.execute(
        f"""INSERT INTO cleanout_orders(
            id,run_id,basin_id,street_segment,chainage_m,basin_profile,reference_basin_id,
            basis,planned_quantity,settled_quantity,settleable_quantity,state,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,0,%s,'ordered',%s) RETURNING {ORDER_SUMMARY}""",
        (uuid4(), run_id, record["id"], record["street_segment"], record["chainage_m"],
         record["basin_profile"], record["reference_basin_id"], Jsonb(basis), planned, planned,
         actor_id),
    ).fetchone()


def retrieve_order(conn, order_id, lock=False):
    statement = f"SELECT {ORDER_SUMMARY} FROM cleanout_orders WHERE id=%s"
    if lock:
        statement += " FOR UPDATE"
    return conn.execute(statement, (order_id,)).fetchone()


def orders_for_run(conn, run_id):
    return conn.execute(
        f"""SELECT {ORDER_SUMMARY} FROM cleanout_orders WHERE run_id=%s
        ORDER BY street_segment, chainage_m, basin_id, id""", (run_id,),
    ).fetchall()


def lock_open_orders(conn, run_id):
    return conn.execute(
        f"""SELECT {ORDER_SUMMARY} FROM cleanout_orders
        WHERE run_id=%s AND state IN ('ordered','paused','resumed') ORDER BY id FOR UPDATE""",
        (run_id,),
    ).fetchall()


def update_basis(conn, order_id, basis):
    conn.execute(
        "UPDATE cleanout_orders SET basis=%s, updated_at=now() WHERE id=%s",
        (Jsonb(basis), order_id),
    )


def set_order_state(conn, order_id, state, settleable, pause_reason=None, last_correction_id=None):
    conn.execute(
        """UPDATE cleanout_orders SET state=%s, settleable_quantity=%s, pause_reason=%s,
        last_correction_id=%s, updated_at=now() WHERE id=%s""",
        (state, settleable, pause_reason, last_correction_id, order_id),
    )


def settle_order(conn, order_id, state, settled, settleable):
    """Record a work report's quantity and the resulting open state."""
    conn.execute(
        """UPDATE cleanout_orders SET state=%s, settled_quantity=%s, settleable_quantity=%s,
        updated_at=now() WHERE id=%s""",
        (state, settled, settleable, order_id),
    )


def insert_confirmation(conn, order_id, quantity, note, actor_id):
    return conn.execute(
        f"""INSERT INTO cleanout_confirmations(id,order_id,quantity,note,confirmed_by)
        VALUES (%s,%s,%s,%s,%s) RETURNING {CONFIRMATION_SUMMARY}""",
        (uuid4(), order_id, quantity, note, actor_id),
    ).fetchone()


def confirmations_for_order(conn, order_id):
    return conn.execute(
        f"""SELECT {CONFIRMATION_SUMMARY} FROM cleanout_confirmations
        WHERE order_id=%s ORDER BY action_seq""", (order_id,),
    ).fetchall()


def insert_event(conn, run_id, order_id, action, state, detail, actor_id):
    conn.execute(
        """INSERT INTO cleanout_events(order_id,run_id,action,state,detail,actor_id)
        VALUES (%s,%s,%s,%s,%s,%s)""",
        (order_id, run_id, action, state, Jsonb(detail), actor_id),
    )


def events_for_order(conn, order_id):
    return conn.execute(
        """SELECT id, action, state, detail, actor_id, created_at
        FROM cleanout_events WHERE order_id=%s ORDER BY id""", (order_id,),
    ).fetchall()
