from fastapi import FastAPI, HTTPException, Depends, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field
from datetime import date
from typing import Optional
import psycopg
import psycopg.errors
from psycopg.rows import dict_row

app = FastAPI(
    title="Grand Horizon Hotel - Enterprise DB-RBAC Engine",
    description="Architecture powered by native PostgreSQL User Account Privileges and Dynamic Engine Routing.",
    version="4.2.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

security = HTTPBasic()

# =============================================================================
# GLOBAL POSTGRESQL EXCEPTION INTERCEPTORS
# =============================================================================
@app.exception_handler(psycopg.errors.InsufficientPrivilege)
def postgres_privilege_exception_handler(request, exc):
    """
    Catches native PostgreSQL 42501 Insufficient Privilege errors
    and translates them to standard HTTP 403 Forbidden responses.
    """
    return JSONResponse(
        status_code=status.HTTP_403_FORBIDDEN,
        content={
            "error": "Database Security Policy Violation",
            "detail": "Your assigned PostgreSQL database role lacks direct GRANT permission to execute this query/procedure."
        }
    )

@app.exception_handler(psycopg.errors.RaiseException)
def postgres_trigger_exception_handler(request, exc):
    """
    Catches exceptions raised by database custom triggers (e.g., prevent_double_booking, 
    enforce_booking_lifecycle) and gracefully converts them to client-facing 400 Bad Request errors.
    """
    clean_message = str(exc).replace("ERROR:", "").strip().split("\n")[0]
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={
            "error": "Database Rule Violation",
            "detail": clean_message
        }
    )

# =============================================================================
# DYNAMIC, ROLE-SPECIFIC DATABASE CONNECTION ENGINE
# =============================================================================
def get_db(credentials: HTTPBasicCredentials = Depends(security)):
    """
    Dynamic Engine: Provision connections dynamically using the authentic 
    PostgreSQL user accounts created via SQL scripts.
    """
    db_connection_string = (
        f"dbname=d atabase-name "
        f"user={credentials.username} "
        f"password={credentials.password} "
        f"host=localhost port=5432"
    )
    
    try:
        with psycopg.connect(db_connection_string, row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                yield cur
            conn.commit()
    except psycopg.OperationalError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication Failed: Invalid credentials for PostgreSQL system catalog databases."
        )

# -----------------------------------------------------------------------------
# PYDANTIC DATA TRANSFER SCHEMAS (ALIGNED TO GUEST TABLE)
# -----------------------------------------------------------------------------
class GuestCreateInput(BaseModel):
    f_name: str = Field(..., min_length=1, max_length=20, description="First name of the customer profile")
    last_name: Optional[str] = Field(None, max_length=30, description="Last name of the customer profile")
    contact: Optional[str] = Field(None, max_length=50, description="Primary contact info address or phrase")
    email: Optional[str] = Field(None, max_length=50, description="Email communications channel anchor")

class GuestBookInput(BaseModel):
    guest_id: int
    room_id: int
    check_in: date
    check_out: date

class WaitlistJoinRequest(BaseModel):
    guest_id: int
    room_type: str = Field(..., min_length=1, max_length=1)
    desired_check_in: date
    desired_check_out: date

class StaffBookInput(BaseModel):
    guest_id: int
    room_id: int
    check_in: date
    check_out: date
    total_price: float

class RoomInventoryRequest(BaseModel):
    room_id: int
    room_type: str
    room_price: float
    status: str

class RoomTypeCreateInput(BaseModel):
    room_type: str = Field(..., min_length=1, max_length=1, description="Strict single CHAR structural code (e.g., 'K', 'D', 'X')")
    beds: Optional[str] = Field(None, max_length=40, description="Text description of sleeping arrangements (e.g., '1 King', '2 Twin')")
    base_room_price: float = Field(..., gt=0, description="Nightly rate tariff must be greater than zero")
    bathroom: bool = Field(False)
    kitchen: bool = Field(False)
    ac_heater: bool = Field(False)
    tv: bool = Field(False)
    
class RoomUpdateRequest(BaseModel):
    room_type: Optional[str] = None
    room_price: Optional[float] = None
    status: Optional[str] = None

class NightAuditTrigger(BaseModel):
    target_date: date


# =============================================================================
# SECTION 1: GUEST PORTAL ENDPOINTS
# =============================================================================

@app.get("/api/guest/room-types", tags=["Guest Portal"])
def view_catalog(db = Depends(get_db)):
    db.execute("SELECT * FROM roomtypes;")
    return db.fetchall()

@app.get("/api/guest/availability", tags=["Guest Portal"])
def get_realtime_availability(db = Depends(get_db)):
    db.execute("SELECT roomtype, COUNT(*) as available_rooms FROM rooms WHERE status = 'A' GROUP BY roomtype;")
    return db.fetchall()

@app.post("/api/guest/book", tags=["Guest Portal"])
def guest_secure_booking(payload: GuestBookInput, db = Depends(get_db)):
    days = (payload.check_out - payload.check_in).days
    if days <= 0:
        raise HTTPException(status_code=400, detail="Check-out date must be after check-in date.")

    db.execute("SELECT rt.base_room_price, r.status FROM rooms r JOIN roomtypes rt ON r.roomtype = rt.roomtype WHERE r.roomid = %s;", (payload.room_id,))
    room_data = db.fetchone()
    
    if not room_data:
        raise HTTPException(status_code=404, detail="Selected room does not exist.")
    
    calculated_total = days * float(room_data['base_room_price'])
    db.execute(
        "INSERT INTO bookings (guestId, roomID, check_in, check_out, status, total_price) VALUES (%s, %s, %s, %s, 'Confirmed', %s) RETURNING *;",
        (payload.guest_id, payload.room_id, payload.check_in, payload.check_out, calculated_total)
    )
    return {"message": "Booking processed by database engine.", "booking": db.fetchone()}

@app.post("/api/guest/waitlist", tags=["Guest Portal"])
def register_on_waitlist(payload: WaitlistJoinRequest, db = Depends(get_db)):
    if (payload.desired_check_out - payload.desired_check_in).days <= 0:
        raise HTTPException(status_code=400, detail="Desired check-out date must be after check-in date.")
        
    db.execute(
        "INSERT INTO waitlist (guestID, roomtype, desired_checkin, desired_checkout, status) VALUES (%s, %s, %s, %s, 'Pending') RETURNING *;",
        (payload.guest_id, payload.room_type.upper(), payload.desired_check_in, payload.desired_check_out)
    )
    return {"message": "Added to waitlist.", "waitlist_record": db.fetchone()}


# =============================================================================
# SECTION 2: RECEPTION DESK ENDPOINTS
# =============================================================================

@app.get("/api/reception/guests", tags=["Reception Desk"])
def reception_view_guests(db = Depends(get_db)):
    db.execute("SELECT * FROM guest ORDER BY guestid DESC;")
    return db.fetchall()

@app.get("/api/reception/guests/{guest_id}", tags=["Reception Desk"])
def reception_view_guest_by_id(guest_id: int, db = Depends(get_db)):
    db.execute("SELECT * FROM guest WHERE guestid = %s;", (guest_id,))
    guest = db.fetchone()
    if not guest:
        raise HTTPException(status_code=404, detail="Guest record parameters missing from active matrix ledger.")
    return guest

@app.post("/api/reception/guests", tags=["Reception Desk"])
def reception_create_guest(payload: GuestCreateInput, db = Depends(get_db)):
    clean_email = payload.email.strip().lower() if payload.email else None
    try:
        db.execute(
            "INSERT INTO guest (f_name, last_name, contact, email) VALUES (%s, %s, %s, %s) RETURNING *;",
            (payload.f_name, payload.last_name, payload.contact, clean_email)
        )
        return {"message": "Guest profile securely created via reception desk.", "guest": db.fetchone()}
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"A customer profile matching email '{payload.email}' already exists.")

@app.get("/api/reception/room-types", tags=["Reception Desk"])
def reception_view_room_types(db = Depends(get_db)):
    db.execute("SELECT * FROM roomtypes ORDER BY roomtype ASC;")
    return db.fetchall()

@app.get("/api/reception/available-rooms", tags=["Reception Desk"])
def get_reception_rooms(
    check_in: Optional[date] = None, 
    check_out: Optional[date] = None, 
    db = Depends(get_db)
):
    # If temporal parameters are provided, perform an exclusion check on overlapping bookings
    if check_in and check_out:
        if (check_out - check_in).days <= 0:
            raise HTTPException(status_code=400, detail="Check-out date must be after check-in date.")
            
        query = """
            SELECT roomid, roomtype 
            FROM rooms 
            WHERE status != 'I' 
              AND roomid NOT IN (
                  SELECT roomID 
                  FROM bookings 
                  WHERE status NOT IN ('Cancelled', 'Checked Out')
                    AND check_in < %s 
                    AND check_out > %s
              )
            ORDER BY roomid ASC;
        """
        db.execute(query, (check_out, check_in))
    else:
        # Fallback if dates haven't been selected yet in the UI
        db.execute("SELECT roomid, roomtype FROM rooms WHERE status != 'I' ORDER BY roomid ASC;")
        
    return db.fetchall()

@app.get("/api/reception/bookings", tags=["Reception Desk"])
def reception_view_bookings(db = Depends(get_db)):
    db.execute("SELECT * FROM bookings ORDER BY check_in DESC;")
    return db.fetchall()

@app.get("/api/reception/waitlist", tags=["Reception Desk"])
def reception_view_waitlist(db = Depends(get_db)):
    db.execute("SELECT * FROM waitlist ORDER BY requested_at ASC;")
    return db.fetchall()

@app.post("/api/reception/book", tags=["Reception Desk"])
def reception_override_booking(payload: StaffBookInput, db = Depends(get_db)):
    days = (payload.check_out - payload.check_in).days
    if days <= 0:
        raise HTTPException(status_code=400, detail="Check-out date must be after check-in date.")

    db.execute(
        "INSERT INTO bookings (guestId, roomID, check_in, check_out, status, total_price) VALUES (%s, %s, %s, %s, 'Confirmed', %s) RETURNING *;",
        (payload.guest_id, payload.room_id, payload.check_in, payload.check_out, payload.total_price)
    )
    return {"message": "Booking processed by database engine.", "booking": db.fetchone()}

@app.post("/api/reception/waitlist", tags=["Reception Desk"])
def reception_register_on_waitlist(payload: WaitlistJoinRequest, db = Depends(get_db)):
    if (payload.desired_check_out - payload.desired_check_in).days <= 0:
        raise HTTPException(status_code=400, detail="Desired check-out date must be after check-in date.")

    db.execute(
        "INSERT INTO waitlist (guestID, roomtype, desired_checkin, desired_checkout, status) VALUES (%s, %s, %s, %s, 'Pending') RETURNING *;",
        (payload.guest_id, payload.room_type.upper(), payload.desired_check_in, payload.desired_check_out)
    )
    return {"message": "Guest registered on waitlist via reception desk.", "waitlist_record": db.fetchone()}

@app.put("/api/reception/bookings/{booking_id}/check-in", tags=["Reception Desk"])
def check_in_guest(booking_id: int, db = Depends(get_db)):
    db.execute("UPDATE bookings SET status = 'Checked In' WHERE bookingID = %s RETURNING *;", (booking_id,))
    booking = db.fetchone()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking record not found.")
    return {"status": "Guest checked in successfully.", "data": booking}

@app.put("/api/reception/bookings/{booking_id}/check-out", tags=["Reception Desk"])
def check_out_guest(booking_id: int, db = Depends(get_db)):
    db.execute("UPDATE bookings SET status = 'Checked Out' WHERE bookingID = %s RETURNING *;", (booking_id,))
    booking = db.fetchone()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking record not found.")
    return {"status": "Guest checked out successfully.", "data": booking}

@app.put("/api/reception/bookings/{booking_id}/cancel", tags=["Reception Desk"])
def reception_drop_reservation(booking_id: int, db = Depends(get_db)):
    db.execute("UPDATE bookings SET status = 'Cancelled' WHERE bookingID = %s RETURNING *;", (booking_id,))
    booking = db.fetchone()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking record not found.")
    return {"message": "Reservation dropped.", "booking": booking}


# =============================================================================
# SECTION 3: MANAGEMENT DASHBOARD ENDPOINTS
# =============================================================================

@app.get("/api/manager/guests", tags=["Management Dashboard"])
def manager_view_guests(db = Depends(get_db)):
    db.execute("SELECT * FROM guest ORDER BY guestid DESC;")
    return db.fetchall()

@app.get("/api/manager/guests/{guest_id}", tags=["Management Dashboard"])
def manager_view_guest_by_id(guest_id: int, db = Depends(get_db)):
    db.execute("SELECT * FROM guest WHERE guestid = %s;", (guest_id,))
    guest = db.fetchone()
    if not guest:
        raise HTTPException(status_code=404, detail="Administrative Search Error: Profile parameter target missing.")
    return guest

@app.post("/api/manager/guests", tags=["Management Dashboard"])
def manager_create_guest(payload: GuestCreateInput, db = Depends(get_db)):
    clean_email = payload.email.strip().lower() if payload.email else None
    try:
        db.execute(
            "INSERT INTO guest (f_name, last_name, contact, email) VALUES (%s, %s, %s, %s) RETURNING *;",
            (payload.f_name, payload.last_name, payload.contact, clean_email)
        )
        return {"message": "Guest profile provisioned via administrative override channels.", "guest": db.fetchone()}
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"A customer profile matching email '{payload.email}' already exists.")

@app.post("/api/manager/room-types", tags=["Management Dashboard"])
def add_new_room_type(payload: RoomTypeCreateInput, db = Depends(get_db)):
    clean_type = payload.room_type.strip().upper()
    insert_query = """
        INSERT INTO roomtypes (roomtype, beds, base_room_price, bathroom, kitchen, ac_heater, tv) 
        VALUES (%s, %s, %s, %s, %s, %s, %s) 
        RETURNING *;
    """
    try:
        db.execute(insert_query, (clean_type, payload.beds, payload.base_room_price, payload.bathroom, payload.kitchen, payload.ac_heater, payload.tv))
        return {"message": "New room operational category provisioned.", "room_type": db.fetchone()}
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Category '{clean_type}' already exists.")

@app.get("/api/manager/room-types", tags=["Management Dashboard"])
def manager_view_room_types(db = Depends(get_db)):
    db.execute("SELECT * FROM roomtypes ORDER BY roomtype ASC;")
    return db.fetchall()

@app.get("/api/manager/rooms", tags=["Management Dashboard"])
def manager_view_detailed_rooms(db = Depends(get_db)):
    db.execute("SELECT * FROM rooms ORDER BY roomid ASC;")
    return db.fetchall()

@app.get("/api/manager/bookings", tags=["Management Dashboard"])
def manager_view_bookings(db = Depends(get_db)):
    db.execute("SELECT * FROM bookings ORDER BY check_in DESC;")
    return db.fetchall()

@app.get("/api/manager/waitlist", tags=["Management Dashboard"])
def manager_view_waitlist(db = Depends(get_db)):
    db.execute("SELECT * FROM waitlist ORDER BY requested_at ASC;")
    return db.fetchall()

@app.post("/api/manager/book", tags=["Management Dashboard"])
def manager_override_booking(payload: StaffBookInput, db = Depends(get_db)):
    days = (payload.check_out - payload.check_in).days
    if days <= 0:
        raise HTTPException(status_code=400, detail="Check-out date must be after check-in date.")

    db.execute(
        "INSERT INTO bookings (guestId, roomID, check_in, check_out, status, total_price) VALUES (%s, %s, %s, %s, 'Confirmed', %s) RETURNING *;",
        (payload.guest_id, payload.room_id, payload.check_in, payload.check_out, payload.total_price)
    )
    return {"message": "Booking executed via Manager credential channels.", "booking": db.fetchone()}

@app.post("/api/manager/waitlist", tags=["Management Dashboard"])
def manager_register_on_waitlist(payload: WaitlistJoinRequest, db = Depends(get_db)):
    if (payload.desired_check_out - payload.desired_check_in).days <= 0:
        raise HTTPException(status_code=400, detail="Desired check-out date must be after check-in date.")

    db.execute(
        "INSERT INTO waitlist (guestID, roomtype, desired_checkin, desired_checkout, status) VALUES (%s, %s, %s, %s, 'Pending') RETURNING *;",
        (payload.guest_id, payload.room_type.upper(), payload.desired_check_in, payload.desired_check_out)
    )
    return {"message": "Guest added to waitlist queue by administrative override.", "waitlist_record": db.fetchone()}

@app.put("/api/manager/bookings/{booking_id}/cancel", tags=["Management Dashboard"])
def manager_drop_reservation(booking_id: int, db = Depends(get_db)):
    db.execute("UPDATE bookings SET status = 'Cancelled' WHERE bookingID = %s RETURNING *;", (booking_id,))
    booking = db.fetchone()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking record not found.")
    return {"message": "Reservation terminated by Manager authorization.", "booking": booking}

@app.post("/api/manager/rooms", tags=["Management Dashboard"])
def add_new_room(payload: RoomInventoryRequest, db = Depends(get_db)):
    db.execute(
        "INSERT INTO rooms (roomid, roomtype, roomprice, status) VALUES (%s, %s, %s, %s) RETURNING *;",
        (payload.room_id, payload.room_type.upper(), payload.room_price, payload.status.upper())
    )
    return {"message": "Asset deployed.", "room": db.fetchone()}

@app.put("/api/manager/rooms/{room_id}", tags=["Management Dashboard"])
def adjust_room_properties(room_id: int, payload: RoomUpdateRequest, db = Depends(get_db)):
    fields_to_update, values = [], []
    if payload.room_type is not None:
        fields_to_update.append("roomtype = %s"), values.append(payload.room_type.upper())
    if payload.room_price is not None:
        fields_to_update.append("roomprice = %s"), values.append(payload.room_price)
    if payload.status is not None:
        fields_to_update.append("status = %s"), values.append(payload.status.upper())
        
    if not fields_to_update:
        raise HTTPException(status_code=400, detail="No changes submitted.")
    values.append(room_id)
    db.execute(f"UPDATE rooms SET {', '.join(fields_to_update)} WHERE roomid = %s RETURNING *;", tuple(values))
    return {"message": "Room structure mutated.", "room": db.fetchone()}

@app.put("/api/manager/rooms/{room_id}/nonoperational", tags=["Management Dashboard"])
def mark_room_nonoperational(room_id: int, db = Depends(get_db)):
    db.execute("UPDATE rooms SET status = 'I' WHERE roomid = %s RETURNING *;", (room_id,))
    deactivated_room = db.fetchone()
    if not deactivated_room:
        raise HTTPException(status_code=404, detail="Target Room identifier missing.")
    return {"message": "Room deactivated. Automation triggers activated.", "room": deactivated_room}

@app.post("/api/manager/night-audit", tags=["Management Dashboard"])
def execute_nightly_audit(payload: NightAuditTrigger, db = Depends(get_db)):
    db.execute("SELECT process_hotel_day_close(%s);", (payload.target_date,))
    db.execute("SELECT * FROM revenue_daily WHERE R_date = %s;", (payload.target_date,))
    return {"message": "Audit ledger calculations written.", "ledger_summary": db.fetchone()}

@app.get("/api/manager/financial-analytics", tags=["Management Dashboard"])
def get_revenue_logs(db = Depends(get_db)):
    db.execute("SELECT * FROM revenue_daily ORDER BY R_date DESC;")
    return db.fetchall()

@app.put("/api/manager/bookings/{booking_id}/check-in", tags=["Management Dashboard"])
def manager_check_in_guest(booking_id: int, db = Depends(get_db)):
    """
    Managerial check-in override. Switches reservation status to 'Checked In'.
    """
    db.execute("UPDATE bookings SET status = 'Checked In' WHERE bookingID = %s RETURNING *;", (booking_id,))
    booking = db.fetchone()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking record not found.")
    return {"status": "Guest checked in successfully via Manager override.", "data": booking}


@app.put("/api/manager/bookings/{booking_id}/check-out", tags=["Management Dashboard"])
def manager_check_out_guest(booking_id: int, db = Depends(get_db)):
    """
    Managerial check-out override. Switches reservation status to 'Checked Out'.
    Triggers native database timeline checks.
    """
    db.execute("UPDATE bookings SET status = 'Checked Out' WHERE bookingID = %s RETURNING *;", (booking_id,))
    booking = db.fetchone()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking record not found.")
    return {"status": "Guest checked out successfully via Manager override.", "data": booking}


@app.get("/api/manager/room-history", tags=["Management Dashboard"])
def manager_view_room_history(db = Depends(get_db)):
    """
    Fetch the historical system audit trail monitoring changes to physical room statuses.
    """
    db.execute("SELECT * FROM room_history ORDER BY changed_at DESC;")
    return db.fetchall()


@app.get("/api/manager/price-history", tags=["Management Dashboard"])
def manager_view_price_history(db = Depends(get_db)):
    """
    Fetch the complete audit trail monitoring price-point deviations across all hotel rooms.
    """
    db.execute("SELECT * FROM price_history ORDER BY changed_at DESC;")
    return db.fetchall()


@app.get("/api/manager/users", tags=["Management Dashboard"])
def manager_view_system_users(db = Depends(get_db)):
    """
    Fetch the matrix layout of application user accounts and their mapped structural operational roles.
    """
    db.execute("SELECT username, using_role, guestId FROM users ORDER BY username ASC;")
    return db.fetchall()