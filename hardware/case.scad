// Wall case for Raspberry Pi Zero W, 1.3" OLED, three 6x6x9 buttons and DHT11.
// Measure your parts and change only this block, then export each part:
//   openscad -D 'part="base"' -o base.stl case.scad      (parts: base, lid, clamp)

part = "all";          // all | base | lid | clamp

oled_pcb   = [35.4, 33.5];   // OLED board, width x height
oled_glass = [34.6, 23.2];   // glass, width x height
oled_glass_top = 5.2;        // from the top edge of the board to the glass
oled_view  = [30.4, 16.0];   // window in the lid, a little larger than the lit area
oled_view_top = 7.2;         // from the top edge of the board to the window
oled_glass_h = 1.6;          // glass height above the board
oled_holes = [30.4, 28.5];   // distance between the mounting holes

button_step = 15;            // distance between buttons
button_body = [6.3, 6.3, 3.6];
button_stem = 4.2;           // hole for the 3.5 mm stem

dht = [12.6, 16.0, 6.0];     // DHT11 body: width, height, thickness
plug = [12.5, 8.5];          // hole for the micro-USB power plug, width x height

wall = 2.4;  gap = 0.3;  r = 4;
inner = [74, 102, 40];       // free space: width, height, depth (Dupont plugs need the depth)
outer = [inner.x + 2*wall, inner.y + 2*wall, inner.z + wall];
dht_h = 22;                  // chamber at the bottom, away from the warm Raspberry

$fn = 48;
eps = 0.01;

module rounded(size, r) {
    linear_extrude(size.z) offset(r) offset(-r) square([size.x, size.y]);
}
module post(h, d, hole) {
    difference() { cylinder(h = h, d = d); translate([0, 0, 1]) cylinder(h = h, d = hole); }
}
module corners(w, h) {
    for (x = [0, w], y = [0, h]) translate([x, y, 0]) children();
}

// Raspberry Pi Zero W: 30 x 65 mm standing upright, ports touch the right wall, memory card end down
pi = [30, 65];
pi_pos = [wall + inner.x - 0.6 - pi.x, wall + dht_h + 1.6 + 5];
pi_z = wall + 4.5;           // underside of the board
power_y = pi_pos.y + 54;     // centre of the port marked PWR IN

screws = [[wall + 3.4, wall + 3.4], [outer.x - wall - 3.4, wall + 3.4],
          [wall + 3.4, outer.y - wall - 3.4], [outer.x - wall - 3.4, outer.y - wall - 3.4]];

module base() {
    difference() {
        union() {
            difference() {
                rounded(outer, r);
                translate([wall, wall, wall]) rounded([inner.x, inner.y, outer.z], r - wall + 0.6);
            }
            // shelf that separates the sensor from the warm electronics
            translate([wall, wall + dht_h, wall - eps]) cube([inner.x, 1.6, inner.z - 1]);
            translate([pi_pos.x + 3.5, pi_pos.y + 3.5, wall - eps]) corners(23, 58) post(4.5, 5.6, 2.1);
            // lid screws, M2.5 x 8
            for (p = screws) translate([p.x, p.y, wall - eps]) post(inner.z - 0.2, 6.8, 2.1);
            // DHT11 stands behind the vents, held by two rails
            for (x = [-1, 1]) translate([outer.x/2 + x*(dht.x/2 + 0.8 + gap) - 0.8, wall, wall - eps]) cube([1.6, dht.y - 3, dht.z]);
        }
        // sensor vents: bottom and both sides
        for (i = [0:8]) translate([outer.x/2 - 24 + i*6 - 1, -eps, wall + 4]) cube([2, wall + 2*eps, inner.z - 10]);
        for (x = [-eps, outer.x - wall - eps], i = [0:2]) translate([x, wall + 9 + i*4, wall + 6]) cube([wall + 2*eps, 2, inner.z - 14]);
        // vents above the Raspberry
        for (i = [0:7]) translate([outer.x/2 - 21 + i*6 - 1, outer.y - wall - eps, wall + 6]) cube([2, wall + 2*eps, inner.z - 14]);
        // wires from the sensor to the upper part
        translate([outer.x/2 + 14, wall + dht_h - eps, wall + inner.z - 9]) cube([12, 2, 10]);
        // power plug goes in through the right wall
        translate([outer.x - wall - 1, power_y - plug.x/2, pi_z + 1.4 + 1.4 - plug.y/2]) cube([wall + 2, plug.x, plug.y]);
        // two keyholes for wall screws, away from the Raspberry
        for (y = [wall + dht_h + 12, outer.y - 16]) translate([20, y, -eps]) {
            cylinder(h = wall + 2*eps, d = 8);
            translate([-2, 0, 0]) cube([4, 8, wall + 2*eps]);
        }
    }
}

oled_pos = [(outer.x - oled_pcb.x)/2, outer.y - wall - 6 - oled_pcb.y];
button_y = oled_pos.y - 13;

module lid() {
    difference() {
        union() {
            rounded([outer.x, outer.y, wall], r);
            // rim that centres the lid; cut away where the screw posts are
            difference() {
                translate([wall + gap, wall + gap, wall - eps]) rounded([inner.x - 2*gap, inner.y - 2*gap, 2.5], r - wall);
                translate([wall + gap + 1.4, wall + gap + 1.4, 0]) cube([inner.x - 2*gap - 2.8, inner.y - 2*gap - 2.8, 10]);
                for (p = screws) translate([p.x, p.y, 0]) cylinder(h = 10, d = 8);
                translate([0, wall + dht_h - 0.4, 0]) cube([outer.x, 2.4, 10]);
            }
            // display posts, M2 x 5
            translate([oled_pos.x + (oled_pcb.x - oled_holes.x)/2, oled_pos.y + (oled_pcb.y - oled_holes.y)/2, wall - eps])
                corners(oled_holes.x, oled_holes.y) post(oled_glass_h, 4.4, 1.6);
            // button pockets
            for (i = [-1:1]) translate([outer.x/2 + i*button_step, button_y, wall - eps]) translate([-button_body.x/2 - 1.2, -button_body.y/2 - 1.2, 0])
                cube([button_body.x + 2.4, button_body.y + 2.4, button_body.z - 0.2]);
            for (x = [-1, 1]) translate([outer.x/2 + x*(button_step + 10), button_y, wall - eps]) post(button_body.z - 0.2, 6, 2.1);
        }
        // window with a bevel outside
        translate([(outer.x - oled_view.x)/2, oled_pos.y + oled_pcb.y - oled_view_top - oled_view.y, -eps]) {
            translate([0, 0, 0]) cube([oled_view.x, oled_view.y, 20]);
            hull() {
                translate([-1.2, -1.2, 0]) cube([oled_view.x + 2.4, oled_view.y + 2.4, eps]);
                translate([0, 0, 1.2]) cube([oled_view.x, oled_view.y, eps]);
            }
        }
        for (i = [-1:1]) translate([outer.x/2 + i*button_step, button_y, -eps]) {
            cylinder(h = 20, d = button_stem);
            translate([-button_body.x/2, -button_body.y/2, wall]) cube([button_body.x, button_body.y, 20]);
        }
        for (p = screws) translate([p.x, p.y, -eps]) { cylinder(h = 20, d = 2.9); cylinder(h = 1.4, d1 = 5.4, d2 = 2.9); }
    }
}

// Bar that presses the three buttons into their pockets; the legs go through the slots.
module clamp() {
    w = 2*(button_step + 10) + 7;
    difference() {
        translate([-w/2, -5.5, 0]) rounded([w, 11, 2.2], 2);
        for (i = [-1:1], y = [-1, 1]) translate([i*button_step - 4, y*2.25 - 0.9, -eps]) cube([8, 1.8, 5]);
        for (x = [-1, 1]) translate([x*(button_step + 10), 0, -eps]) cylinder(h = 5, d = 2.9);
    }
}

if (part == "base") base();
if (part == "lid") lid();
if (part == "clamp") clamp();
if (part == "all") {
    base();
    translate([outer.x + 12, 0, 0]) lid();
    translate([outer.x + 12 + outer.x/2, -14, 0]) clamp();
}
