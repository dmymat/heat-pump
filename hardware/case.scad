// Compact case: Raspberry Pi Zero W at the back, 1.3" OLED, three 6x6 buttons and DHT11 at the front.
// All screws are self-tapping M3 with a flat (pan) head, driven straight into the plastic. Seen from the front: x right, y up, z to the viewer.
// Export:  openscad -D 'part="base"' -o stl/base.stl case.scad     (base, lid, holder, bracket, clips, fit)
// "fit" is a thin plate with all front openings: print it first and try your parts on it.
part = "all";

// ---- measure your parts, change only this block ----
oled      = [35.4, 33.5];    // board
oled_hole = [30.4, 28.5];    // distance between its holes
oled_win  = [31.4, 18.0];    // window
oled_win_top = 6.6;          // from the top edge of the board to the window
btn_body  = [6.3, 6.3, 3.6]; // button without the stem
btn_stem  = 4.2;             // hole for the 3.5 mm stem
dht       = [12.6, 16.0, 5.6];
buzzer    = [13.4, 33.5];    // board of the buzzer module
plug      = [12.5, 8.5];     // body of the micro-USB power plug

wall = 2;  face = 3;  gap = 0.3;  rad = 4;
in = [40, 82, 30];           // free space inside
m3 = 2.6;  m3_free = 3.4;    // hole for the thread / hole the screw passes
head = [6.6, 2.4];           // recess for the screw head: diameter, depth
boss = 1.5;                  // the face is thicker by this under the corner screws
$fn = 48;  e = 0.01;

function Y(d) = in.y - d;    // d is measured from the top, as on the photo
posts = [for (x = [3.5, in.x - 3.5], y = [3.5, in.y - 3.5]) [x, y]];

buz_top = 10;  buz_z = 8.9;  buz_deep = 11.5;    // place of the buzzer board; its back side from the left wall
buz_screws = [26.4, 32.5];

// Raspberry: memory card up, ports to the left, pins to the right
pi = [30, 65, 1.4];
pi_at = [0.8, Y(8.3 + 65), 4];                  // z is measured from the inner side of the back
pi_top = pi_at.z + pi.z;
clip_at = [[28, Y(4.1), 0], [15, Y(8.3 + 65 + 4.1), 180]];
power_y = Y(8.3 + 54);

oled_at = [(in.x - oled.x)/2, Y(7.6 + oled.y)];
btns = [[8.3, Y(48)], [19.6, Y(48)], [8.3, Y(63)]];
dht_at = [31.6, Y(65.4)];                       // centre
hold = [[14, Y(55.5)], [19.6, Y(63)]];         // screws of the holder
sink = 1;                                       // pockets go this deep into the face
back = 7.6;                      // flat back side of the holder, from the inner side of the face

module box(s, r) { linear_extrude(s.z) offset(r) offset(-r) square([s.x, s.y]); }
module boxc(x, y, z) { translate([-x/2, -y/2, 0]) cube([x, y, z]); }

module base() difference() {
    union() {
        difference() {
            translate([-wall, -wall, -wall]) box([in.x + 2*wall, in.y + 2*wall, in.z + wall], rad);
            box([in.x, in.y, in.z + 1], rad - wall);
        }
        intersection() {
            translate([0, 0, -e]) box([in.x, in.y, in.z], rad - wall);
            for (p = posts) translate([p.x, p.y, 0]) { cylinder(h = in.z - boss, d = 7.4); translate([p.x < 9 ? -4 : 0, -3.7, 0]) cube([4, 7.4, in.z - boss]); }
        }
        // seats for the board, pegs go into its holes (the holes are 2.75 mm, too small for M3)
        for (x = [3.5, 26.5], y = [3.5, 61.5]) translate([pi_at.x + x, pi_at.y + y, -e]) { cylinder(h = pi_at.z, d = 5.6); cylinder(h = pi_top + 0.8, d = 2.4); }
        for (c = clip_at) translate([c.x, c.y, -e]) cylinder(h = pi_top - 0.3, d = 6.6);
        // two bosses for the buzzer bracket, sloped below so that they print without supports
        for (d = buz_screws) translate([0, Y(d) + 3.2, 0]) rotate([90, 0, 0]) linear_extrude(6.4) polygon([[-e, 9], [-e, buz_z + buzzer.x], [6.6, buz_z + buzzer.x], [6.6, 15.6]]);
    }
    for (p = posts) translate([p.x, p.y, in.z - 16]) cylinder(h = 20, d = m3);
    for (c = clip_at) translate([c.x, c.y, -wall + 0.8]) cylinder(h = 20, d = m3);
    // power plug
    translate([-wall - 1, power_y - plug.x/2, pi_top + 1.4 - plug.y/2]) cube([wall + 2, plug.x, plug.y]);
    for (d = buz_screws) translate([3.3, Y(d), 15.4]) cylinder(h = 10, d = m3);
    // sound of the buzzer
    translate([-wall - 1, Y(buz_top + 6.5), buz_z + buzzer.x/2]) rotate([0, 90, 0]) cylinder(h = wall + 2, d = 4);
}

module openings(deep) {        // everything seen on the front; z = 0 is the inner side of the face
    w = [in.x/2, oled_at.y + oled.y - oled_win_top - oled_win.y/2];
    translate([w.x, w.y, -1]) boxc(oled_win.x, oled_win.y, deep + 2);
    translate([w.x, w.y, 0]) hull() { translate([0, 0, deep - 1.6]) boxc(oled_win.x, oled_win.y, e); translate([0, 0, deep + e]) boxc(oled_win.x + 3, oled_win.y + 3, e); }
    for (b = btns) translate([b.x, b.y, -1]) cylinder(h = deep + 2, d = btn_stem);
    for (i = [-2 : 2], j = [-2 : 3]) translate([dht_at.x + i*2.3, dht_at.y + j*2.3 - 1.1, -1]) boxc(1.4, 1.4, deep + 2);
    for (p = posts) translate([p.x, p.y, -3]) cylinder(h = deep + 4, d = m3_free);
}

module lid() difference() {     // drawn in place: the inner side is z = 0, the parts hang down
    union() {
        translate([-wall, -wall, 0]) box([in.x + 2*wall, in.y + 2*wall, face], rad);
        difference() {          // rim
            translate([gap, gap, -2]) box([in.x - 2*gap, in.y - 2*gap, 2 + e], rad - wall);
            translate([gap + 1.2, gap + 1.2, -3]) box([in.x - 2*gap - 2.4, in.y - 2*gap - 2.4, 4], 1);
            for (p = posts) translate([p.x, p.y, -3]) boxc(8.2, 8.2, 3);
        }
        for (p = posts) translate([p.x, p.y, 0.1 - boss]) cylinder(h = boss, d = 6.4);
        for (x = [-1, 1], y = [-1, 1]) translate([in.x/2 + x*oled_hole.x/2, oled_at.y + oled.y/2 + y*oled_hole.y/2, -1.8]) cylinder(h = 1.8 + e, d = 5);
        for (b = btns) translate([b.x, b.y, -(btn_body.z - sink) + 0.2]) boxc(btn_body.x + 3.2, btn_body.y + 3.2, btn_body.z - sink);
        translate([dht_at.x, dht_at.y - 0.6, -3]) boxc(dht.x + 2.4, dht.y + 1.2, 3 + e);
        for (h = hold) translate([h.x, h.y, -(btn_body.z - sink)]) cylinder(h = btn_body.z - sink + e, d = 6);
    }
    openings(face);
    for (x = [-1, 1], y = [-1, 1]) translate([in.x/2 + x*oled_hole.x/2, oled_at.y + oled.y/2 + y*oled_hole.y/2, -3]) cylinder(h = 3 + face - 0.7, d = m3);
    for (b = btns) translate([b.x, b.y, -10]) boxc(btn_body.x, btn_body.y, 10 + sink);
    translate([dht_at.x, dht_at.y, -10]) boxc(dht.x, dht.y + e, 10 + sink);
    translate([dht_at.x, dht_at.y + dht.y/2, -10]) boxc(11, 3, 10);          // legs of the sensor
    for (h = hold) translate([h.x, h.y, -10]) cylinder(h = 10 + face - 0.7, d = m3);
    for (p = posts) translate([p.x, p.y, face - head.y]) cylinder(h = head.y + 1, d = head.x);
}

// Comb that presses the buttons and the sensor to the face. The legs of the buttons point up and down,
// every space around them is open, so buttons go in with the wires already soldered. Flat side down when printed.
module holder() difference() {
    t = back - (btn_body.z - sink);
    union() {
        translate([11.6, btns[2].y - 5.5, -back]) box([4.8, btns[0].y - btns[2].y + 7.6, t], 0.8);          // spine
        for (b = [btns[0], btns[2]]) translate([b.x - 3.6, b.y - 2.1, -back]) cube([8, 4.2, t]);            // fingers
        translate([14, btns[1].y - 2.1, -back]) cube([btns[1].x + 3.6 - 14, 4.2, t]);
        translate([11.6, btns[2].y - 5.5, -back]) box([14, 10, t], 0.8);                                    // foot
        translate([20, dht_at.y - 4, -back]) box([dht_at.x + dht.x/2 - 20, 8, back - (dht.z - sink)], 0.8); // sensor
        translate([hold[0].x, hold[0].y, -back]) cylinder(h = t, d = 7.4);
    }
    for (h = hold) translate([h.x, h.y, -back - 1]) cylinder(h = back + 1, d = m3_free);
    translate([dht_at.x, dht_at.y, -(dht.z - sink)]) boxc(dht.x + 3, dht.y, 10);
}

module clip() difference() {    // presses the edge of the Raspberry, screw at the origin, board towards -y
    translate([-3.5, -5.9, 0]) cube([7, 9.2, 3]);
    translate([0, 0, -1]) cylinder(h = 5, d = m3_free);
}

// Holds the buzzer board by its edges, so the place of the hole in the board does not matter.
// The buzzer looks at the hole in the left wall, the pins point down. Screws go in from the front.
module bracket() difference() {
    y0 = Y(buz_top + buzzer.y - 1);
    union() {
        translate([12.9, y0, buz_z - 1.8]) cube([1.7, buzzer.y + 0.4, buzzer.x + 3.8]);                         // back
        translate([0.3, y0, buz_z + buzzer.x]) cube([14.3, buzzer.y + 0.4, 2]);                                // flange
        translate([8.7, y0 - 2.4, buz_z - 1.8]) cube([5.9, buzzer.y + 2.8, 1.8]);                              // lip
        for (z = [buz_z - e, buz_z + buzzer.x - 1.4 + e]) translate([buz_deep, y0, z]) cube([13 - buz_deep, buzzer.y - 1, 1.4]);
        translate([8.7, Y(buz_top), buz_z - 1.8]) cube([5.9, 1.4, buzzer.x + 1.8]);                            // stop
        translate([8.7, y0 - 2.4, buz_z - e]) cube([5.9, 1.4, 1.6]);                                            // stop
    }
    for (d = buz_screws) translate([3.3, Y(d), 0]) cylinder(h = 40, d = m3_free);
}

module fit() difference() {
    translate([-wall, -wall, 0]) box([in.x + 2*wall, in.y + 2*wall, 0.8], rad);
    translate([0, 0, 0]) openings(0.8);
    for (x = [-1, 1], y = [-1, 1]) translate([in.x/2 + x*oled_hole.x/2, oled_at.y + oled.y/2 + y*oled_hole.y/2, -1]) cylinder(h = 3, d = 3);
}

module bracket_print() translate([0, 0, 14.6]) rotate([0, 90, 0]) translate([0, -Y(43), 0]) bracket();
module lid_print() translate([in.x, 0, face]) rotate([0, 180, 0]) lid();
module holder_print() translate([0, 0, back]) holder();
if (part == "base") translate([0, 0, wall]) base();
if (part == "lid") lid_print();
if (part == "holder") holder_print();
if (part == "clips") { for (i = [0, 1]) translate([i*10, 0, 0]) clip(); }
if (part == "bracket") bracket_print();
if (part == "fit") fit();
if (part == "all") { translate([0, 0, wall]) base(); translate([55, 0, 0]) lid_print(); translate([110, 0, 0]) holder_print(); translate([170, 0, 0]) bracket_print(); translate([140, 20, 0]) { clip(); translate([10, 0, 0]) clip(); } }
