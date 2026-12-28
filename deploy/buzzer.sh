#!/bin/sh
# Called by udev when the PWM driver appears. The module sounds on LOW, so 100 % duty is silence.
cd /sys/class/pwm/pwmchip0 || exit 0
[ -d pwm0 ] || echo 0 > export
echo 370370 > pwm0/period
echo 370370 > pwm0/duty_cycle
echo 1 > pwm0/enable
chgrp gpio pwm0/period pwm0/duty_cycle
chmod 0664 pwm0/period pwm0/duty_cycle
