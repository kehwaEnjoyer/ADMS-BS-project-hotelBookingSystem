CREATE OR REPLACE FUNCTION process_waitlist_release()
RETURNS TRIGGER AS $$
DECLARE
    v_waitlist_id INT;
    v_guest_id INT;
    v_check_in DATE;
    v_check_out DATE;
    v_days INT;
    v_total_price DECIMAL(10,2);
    v_should_run BOOLEAN := FALSE;
BEGIN
    -- Execute if a room is provisioned as operational OR escapes an 'I' (Maintenance) block
    IF TG_OP = 'INSERT' AND NEW.status != 'I' THEN
        v_should_run := TRUE;
    ELSIF TG_OP = 'UPDATE' AND NEW.status != 'I' AND (OLD.status = 'I' OR OLD.roomtype != NEW.roomtype) THEN
        v_should_run := TRUE;
    END IF;

    IF v_should_run THEN
        -- Locate the oldest pending waitlist customer who fits into this asset's timeline gaps
        SELECT w.waitlist_id, w.guestID, w.desired_checkin, w.desired_checkout
        INTO v_waitlist_id, v_guest_id, v_check_in, v_check_out
        FROM waitlist w
        WHERE w.roomtype = NEW.roomtype 
          AND w.status = 'Pending'
          AND NOT EXISTS (
              SELECT 1 
              FROM bookings b
              WHERE b.roomID = NEW.roomID
                AND b.status NOT IN ('Cancelled', 'Checked Out')
                AND b.check_in < w.desired_checkout
                AND b.check_out > w.desired_checkin
          )
        ORDER BY w.requested_at ASC
        LIMIT 1;

        IF FOUND THEN
            v_days := v_check_out - v_check_in;
            v_total_price := v_days * NEW.roomprice;

            -- Log the reservation automatically
            INSERT INTO bookings (guestId, roomID, check_in, check_out, status, total_price)
            VALUES (v_guest_id, NEW.roomID, v_check_in, v_check_out, 'Confirmed', v_total_price);

            UPDATE waitlist SET status = 'Fulfilled' WHERE waitlist_id = v_waitlist_id;

        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Remove the restrictive old trigger
DROP TRIGGER IF EXISTS trigger_room_availability ON rooms;

-- Create the trigger
CREATE TRIGGER trigger_room_inventory_changes
AFTER INSERT OR UPDATE ON rooms
FOR EACH ROW
EXECUTE FUNCTION process_waitlist_release();

CREATE OR REPLACE FUNCTION log_room_price_change()
RETURNS TRIGGER AS $$
BEGIN
    -- Only log if the price actually changed
    IF OLD.roomprice IS DISTINCT FROM NEW.roomprice THEN
        INSERT INTO price_history (room_id, old_price, new_price, changed_by)
        VALUES (NEW.roomID, OLD.roomprice, NEW.roomprice, CURRENT_USER);
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trigger_log_room_price
AFTER UPDATE OF roomprice ON rooms
FOR EACH ROW
EXECUTE FUNCTION log_room_price_change();


CREATE OR REPLACE FUNCTION update_booking_timestamp()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trigger_booking_timestamp
BEFORE UPDATE ON bookings
FOR EACH ROW
EXECUTE FUNCTION update_booking_timestamp();

CREATE OR REPLACE FUNCTION process_booking_release()
RETURNS TRIGGER AS $$
DECLARE
    v_waitlist_id INT;
    v_guest_id INT;
    v_check_in DATE;
    v_check_out DATE;
    v_days INT;
    v_total_price DECIMAL(10,2);
    v_room_type CHAR;
    v_room_price DECIMAL(10,2);
    v_room_status CHAR;
BEGIN
    -- Fire if a reservation is officially dropped OR completes its departure lifecycle
    IF (NEW.status LIKE 'Cancelled%' AND OLD.status NOT LIKE 'Cancelled%') 
       OR (NEW.status = 'Checked Out' AND OLD.status != 'Checked Out') THEN
        
        -- Fetch current status properties
        SELECT roomtype, roomprice, status 
        INTO v_room_type, v_room_price, v_room_status
        FROM rooms 
        WHERE roomID = OLD.roomID;

        -- Hard stop: If the asset is broken or down for maintenance ('I'), route nobody here
        IF v_room_status = 'I' THEN
            RETURN NEW;
        END IF;

        -- Find waitlist entries that can slide safely into this room's updated timeline schedule
        SELECT w.waitlist_id, w.guestID, w.desired_checkin, w.desired_checkout
        INTO v_waitlist_id, v_guest_id, v_check_in, v_check_out
        FROM waitlist w
        WHERE w.roomtype = v_room_type 
          AND w.status = 'Pending'
          AND NOT EXISTS (
              SELECT 1 
              FROM bookings b
              WHERE b.roomID = OLD.roomID
                AND b.status NOT IN ('Cancelled', 'Checked Out')
                AND b.check_in < w.desired_checkout
                AND b.check_out > w.desired_checkin
          )
        ORDER BY w.requested_at ASC
        LIMIT 1;

        IF FOUND THEN
            v_days := v_check_out - v_check_in;
            v_total_price := v_days * v_room_price;

            INSERT INTO bookings (guestId, roomID, check_in, check_out, status, total_price)
            VALUES (v_guest_id, OLD.roomID, v_check_in, v_check_out, 'Confirmed', v_total_price);

            UPDATE waitlist SET status = 'Fulfilled' WHERE waitlist_id = v_waitlist_id;

        ELSE
            -- No waitlist match found. If a booking for TODAY was dropped, flip room back to 'A'
            -- But double check that no other active overlap booking is currently checked-in right now!
            IF OLD.check_in <= CURRENT_DATE AND OLD.check_out > CURRENT_DATE THEN
                IF NOT EXISTS (
                    SELECT 1 FROM bookings 
                    WHERE roomID = OLD.roomID 
                      AND status = 'Checked In'
                      AND check_in <= CURRENT_DATE AND check_out > CURRENT_DATE
                ) THEN
                    UPDATE rooms SET status = 'A' WHERE roomID = OLD.roomID;
                END IF;
            END IF;
        END IF;
        
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER;

-- Re-bind the updated release logic to the bookings table execution hook
DROP TRIGGER IF EXISTS trigger_on_booking_cancellation ON bookings;

CREATE TRIGGER trigger_on_booking_release
AFTER UPDATE OF status ON bookings
FOR EACH ROW
EXECUTE FUNCTION process_booking_release();


CREATE OR REPLACE FUNCTION handle_room_nonoperational()
RETURNS TRIGGER AS $$
DECLARE
    v_booking RECORD;
    v_alt_room_id INT;
BEGIN
    -- Detect when a room is changed to 'I' (Inactive/Non-operational)
    IF NEW.status = 'I' AND OLD.status != 'I' THEN
        
        -- 1. Loop through all future or currently active confirmed bookings for this room
        FOR v_booking IN 
            SELECT bookingid, guestId, check_in, check_out, total_price
            FROM bookings
            WHERE roomID = NEW.roomID 
              AND status = 'Confirmed' 
              AND check_out >= CURRENT_DATE
        LOOP
            
            -- 2. Try to find an alternative operational room of the same type with NO overlapping bookings
            SELECT r.roomID
            INTO v_alt_room_id
            FROM rooms r
            WHERE r.roomtype = OLD.roomtype
              AND r.roomID != NEW.roomID  -- Don't assign it back to itself
              AND r.status != 'I'         -- The alternative room must be operational
              AND NOT EXISTS (            -- Ensure no conflicting bookings exist on the alternative room
                  SELECT 1 
                  FROM bookings b
                  WHERE b.roomID = r.roomID
                    AND b.status NOT IN ('Cancelled', 'Checked Out')
                    AND b.check_in < v_booking.check_out
                    AND b.check_out > v_booking.check_in
              )
            ORDER BY r.roomID ASC         -- Grab the lowest available room number
            LIMIT 1;

            -- 3. Branching logic based on whether a replacement asset was found
            IF FOUND THEN
                -- Alternative room is available! Smoothly reassign the guest
                UPDATE bookings
                SET roomID = v_alt_room_id,
                    updated_at = CURRENT_TIMESTAMP
                WHERE bookingid = v_booking.bookingid;
                
                
            ELSE
                -- No room available anywhere. Displace guest to the waitlist queue
                INSERT INTO waitlist (guestID, roomtype, desired_checkin, desired_checkout, status)
                VALUES (v_booking.guestId, OLD.roomtype, v_booking.check_in, v_booking.check_out, 'Pending');

                -- Mark the original reservation block as Cancelled
                UPDATE bookings
                SET status = 'Cancelled',
                    updated_at = CURRENT_TIMESTAMP
                WHERE bookingid = v_booking.bookingid;
            END IF;

        END LOOP;
    END IF;
    
    RETURN NEW;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER;

drop trigger trigger_room_nonoperational on rooms;

-- Bind the trigger to the rooms table
CREATE TRIGGER trigger_room_nonoperational    AFTER UPDATE OF Status ON rooms
    FOR EACH ROW
    EXECUTE FUNCTION handle_room_nonoperational();

CREATE OR REPLACE FUNCTION prevent_double_booking()
RETURNS TRIGGER AS $$
BEGIN
    -- 1. If this reservation is being canceled or archived, skip validation
    IF NEW.status LIKE 'Cancelled%' OR NEW.status = 'Checked Out' THEN
        RETURN NEW;
    END IF;

    -- 2. Scan for active timeline collisions on the exact same physical room
    IF EXISTS (
        SELECT 1 
        FROM bookings
        WHERE roomID = NEW.roomID
          -- Ensure an update doesn't trigger a false collision against its historical self
          AND bookingID IS DISTINCT FROM NEW.bookingID 
          -- Only match against active operational status locks
          AND status NOT LIKE 'Cancelled%'
          AND status != 'Checked Out'
          -- The Mathematical Date Overlap Core Formula
          AND check_in < NEW.check_out
          AND check_out > NEW.check_in
    ) THEN
        RAISE EXCEPTION 'Double Booking Blocked: Room ID % has an existing active reservation that conflicts with the requested window (% to %).', 
            NEW.roomID, NEW.check_in, NEW.check_out;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Bind the validation check to run BEFORE write events occur on the ledger
DROP TRIGGER IF EXISTS trigger_validate_double_booking ON bookings;
CREATE TRIGGER trigger_validate_double_booking
BEFORE INSERT OR UPDATE OF roomID, check_in, check_out, status ON bookings
FOR EACH ROW
EXECUTE FUNCTION prevent_double_booking();

CREATE OR REPLACE FUNCTION process_hotel_day_close(p_target_date DATE DEFAULT CURRENT_DATE)
RETURNS VOID AS $$
DECLARE
    v_occupied_rooms INT;
    v_daily_revenue DECIMAL(10,2);
BEGIN
    -- 1. Calculate active occupancy and segmented revenue for the target date
    SELECT 
        COUNT(bookingID),
        COALESCE(SUM(total_price / (check_out - check_in)), 0.00)
    INTO 
        v_occupied_rooms,
        v_daily_revenue
    FROM bookings
    WHERE status = 'Checked In'  -- Only count guests physically in the hotel
      AND check_in <= p_target_date 
      AND check_out > p_target_date; -- A guest checking out today doesn't pay for tonight

    -- 2. Upsert the final calculated values into revenue_daily
    INSERT INTO revenue_daily (R_date, total_rev, occupied_rooms)
    VALUES (p_target_date, v_daily_revenue, v_occupied_rooms)
    ON CONFLICT (R_date) 
    DO UPDATE SET 
        total_rev = EXCLUDED.total_rev,
        occupied_rooms = EXCLUDED.occupied_rooms;

END;
$$ LANGUAGE plpgsql
SECURITY DEFINER; -- Runs with admin privileges so frontend apps can trigger it without raw table access
-- Schedule the night audit to run at 23:59 (11:59 PM) every single night using the pg_cron extension
--SELECT cron.schedule('hotel_night_audit', '59 23 * * *', 'SELECT process_hotel_day_close();');

CREATE OR REPLACE FUNCTION validate_room_state()
RETURNS TRIGGER AS $$
BEGIN
    -- Rule 5: Insertion check
    IF TG_OP = 'INSERT' AND NEW.status = 'O' THEN
        RAISE EXCEPTION 'Insertion Blocked: New assets cannot be created with an Occupied (O) status.';
    END IF;

    -- State Transition Validations
    IF TG_OP = 'UPDATE' AND OLD.status IS DISTINCT FROM NEW.status THEN
        IF OLD.status = 'O' AND NEW.status = 'I' THEN
            RAISE EXCEPTION 'State Transition Blocked: Room ID % cannot go from Occupied (O) directly to Inactive (I). Check out guest first', NEW.roomID;
        END IF;

        IF OLD.status = 'I' AND NEW.status = 'O' THEN 
            RAISE EXCEPTION 'State Transition Blocked: Room ID % cannot go from Inactive (I) directly to Occupied (O). Make room availaiable first', NEW.roomID;
        END IF;

        IF OLD.status = 'O' AND NEW.status = 'A' THEN
            IF EXISTS (
                SELECT 1 FROM bookings 
                WHERE roomID = NEW.roomID AND status = 'Checked In'
            ) THEN
                RAISE EXCEPTION 'State Transition Blocked: Room ID % has an active guest Checked In.', NEW.roomID;
            END IF;
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

drop trigger if exists trg_rooms_before_validate on rooms;

-- Bind as a BEFORE trigger
CREATE TRIGGER trg_rooms_before_validate
BEFORE INSERT OR UPDATE of Status ON rooms
FOR EACH ROW
EXECUTE FUNCTION validate_room_state();


CREATE OR REPLACE FUNCTION log_room_history()
RETURNS TRIGGER AS $$
BEGIN
    IF (TG_OP = 'INSERT') OR (TG_OP = 'UPDATE' AND OLD.status IS DISTINCT FROM NEW.status) THEN
        INSERT INTO room_history (room_id, status, changed_by)
        VALUES (NEW.roomID, NEW.status, CURRENT_USER);
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

-- Bind as an AFTER trigger
CREATE TRIGGER trg_rooms_after_log
AFTER INSERT OR UPDATE ON rooms
FOR EACH ROW
EXECUTE FUNCTION log_room_history();

CREATE OR REPLACE FUNCTION process_booking_checkin()
RETURNS TRIGGER AS $$
BEGIN
    -- Rule: Execute if a booking is freshly created as 'Checked In' (Walk-ins)
    -- OR if an existing booking transitions into a 'Checked In' status.
    IF (TG_OP = 'INSERT' AND NEW.status = 'Checked In') OR
       (TG_OP = 'UPDATE' AND NEW.status = 'Checked In' AND (OLD.status IS DISTINCT FROM NEW.status OR OLD.roomID IS DISTINCT FROM NEW.roomID)) THEN
        
        -- Automatically upgrade the physical room status to Occupied
        UPDATE rooms 
        SET status = 'O' 
        WHERE roomID = NEW.roomID;
        
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Drop the trigger if it already exists to avoid duplication conflicts
DROP TRIGGER IF EXISTS trigger_on_booking_checkin ON bookings;

-- Bind the trigger to catch both creation and status adjustments on bookings
CREATE TRIGGER trigger_on_booking_checkin
AFTER INSERT OR UPDATE OF status, roomID ON bookings
FOR EACH ROW
EXECUTE FUNCTION process_booking_checkin();