
create table RoomTypes(Roomtype char unique primary key,
						beds varchar(40), base_room_price decimal(10,2) not null, 
						bathroom bool default false, kitchen bool default false, ac_heater bool default false, tv bool default false);

create table rooms(roomID serial primary key, RoomType char,
					constraint fk_RoomType foreign key (RoomType)
					references RoomTypes(Roomtype),RoomPrice decimal(10,2) not null, Status char not null ,CONSTRAINT chk_allowable_room_states 
CHECK (status IN ('O', 'A', 'I')));

create table guest(guestId serial primary key, f_name varchar(20) not null , last_name varchar(30), contact varchar(50),
					email varchar(50), regestered_at date default current_date);

create table if not exists users(username varchar(30) unique primary key, using_role varchar(20) not null,
					guestId int ,constraint fk_guestId foreign key(guestId)
					references guest(guestId));
					
create table bookings( bookingID serial primary key ,
						guestId int, constraint fk_guestId foreign key (guestId)
						references guest(guestId),
						roomID int, constraint fk_roomID foreign key (roomID) 
						references rooms(roomID),
						check_in date not null, check_out date not null ,
						constraint check_date_order check (check_in < check_out), status varchar(20) not null ,
						total_price int not null, created_at timestamp default current_timestamp, updated_at timestamp default current_timestamp);

create table room_history(history_id serial primary key, room_id int,constraint fk_roomid foreign key(room_id) references rooms(roomID),
                        status varchar(20) not null, changed_at timestamp default current_timestamp , changed_by varchar, 
						constraint fk_username foreign key (changed_by) references users(username)
						);

create table price_history(p_history_id  serial primary key, room_id int, 
						constraint fk_roomid foreign key (room_id) references rooms(roomID),
						old_price decimal(10,2) not null, new_price decimal(10,2) not null, changed_at timestamp default current_timestamp,
						changed_by varchar, 	
						constraint fk_username foreign key (changed_by) references users(username)
						);

create table waitList(waitlist_id serial primary key, guestID int,
						constraint fk_guestid foreign key(guestID) references guest (guestId),
						roomtype char, 
						constraint fk_roomtype foreign key (roomtype) references RoomTypes(Roomtype),
						desired_checkin date not null, desired_checkout date not null, requested_at timestamp default current_timestamp, status varchar(20) not null
						);

create table revenue_daily(R_date date primary key, total_rev decimal(10,2), occupied_rooms int
);

SELECT * FROM guest;

SELECT * FROM users;

SELECT * FROM RoomTypes;

SELECT * FROM rooms;

SELECT * FROM bookings;

SELECT * FROM room_history;

SELECT * FROM price_history;

SELECT * FROM waitList;

SELECT * FROM revenue_daily;
