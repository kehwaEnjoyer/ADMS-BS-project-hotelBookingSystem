CREATE ROLE db_admin;

-- Grant all privileges on the schema
GRANT ALL PRIVILEGES ON SCHEMA public TO db_admin;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO db_admin;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO db_admin;

-- Default privileges for tables/sequences created in the future
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL PRIVILEGES ON TABLES TO db_admin;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL PRIVILEGES ON SEQUENCES TO db_admin;

CREATE ROLE db_manager;

GRANT USAGE ON SCHEMA public TO db_manager;

-- Grant full DML (Data Manipulation) on all existing tables
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO db_manager;
-- Grant sequence access so they can generate IDs for new rows
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO db_manager;

-- Apply to any tables created in the future
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO db_manager;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO db_manager;

CREATE ROLE db_reception;

GRANT USAGE ON SCHEMA public TO db_reception;

-- 1. Full access to manage guests, bookings, and the waitlist
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE guest, bookings, waitlist TO db_reception;

-- 2. Limited access to rooms (can view them and update their status/availability)
GRANT SELECT, UPDATE (status) ON TABLE rooms TO db_reception;

-- 3. Read-only access to view room configurations
GRANT SELECT ON TABLE roomtypes TO db_reception;

-- 4. Permission to log changes to the room history
GRANT SELECT, INSERT ON TABLE room_history TO db_reception;

-- 5. Grant usage on the auto-increment sequences for the tables they insert into
GRANT USAGE, SELECT ON SEQUENCE 
    guest_guestid_seq, 
    bookings_bookingid_seq, 
    waitlist_waitlist_id_seq, 
    room_history_history_id_seq 
TO db_reception;

CREATE ROLE db_guest;

GRANT USAGE ON SCHEMA public TO db_guest;

-- 1. Can view room options, but can't alter them
GRANT SELECT ON TABLE roomtypes, rooms TO db_guest;

-- 2. Can view and create rows in guest profiles and bookings
GRANT SELECT, INSERT ON TABLE guest, bookings TO db_guest;

-- 3. Grant usage on the specific sequences needed to generate booking and guest IDs
GRANT USAGE, SELECT ON SEQUENCE guest_guestid_seq, bookings_bookingid_seq TO db_guest;

-- Create users with login passwords
CREATE USER admin_user WITH PASSWORD 'admin';
CREATE USER manager_user WITH PASSWORD 'manager';
CREATE USER frontdesk_user WITH PASSWORD 'reception';
CREATE USER portal_guest WITH PASSWORD 'guest';

-- Bind users to roles
GRANT db_admin TO admin_user;
GRANT db_manager TO manager_user;
GRANT db_reception TO frontdesk_user;
GRANT db_guest TO portal_guest;