package org.firstinspires.ftc.teamcode;

import com.qualcomm.robotcore.hardware.HardwareMap;
import com.seattlesolvers.solverslib.command.SubsystemBase;
import com.seattlesolvers.solverslib.hardware.motors.MotorEx;
import org.firstinspires.ftc.teamcode.Constants.ArmConstants;

/** The arm: one motor that turns it through gears. */
public class Arm extends SubsystemBase {
    /**
     * How far the arm turns for one count of the motor's encoder. With a wrong gear ratio every angle is wrong, and
     * nothing reports an error.
     */
    static final double DEGREES_PER_COUNT =
            360.0 / (ArmConstants.ENCODER_COUNTS_PER_MOTOR_TURN * ArmConstants.GEAR_RATIO);

    private final MotorEx motor;

    public Arm(HardwareMap hardwareMap) {
        motor = new MotorEx(hardwareMap, ArmConstants.MOTOR_NAME);
        motor.resetEncoder();
        // From here on, getDistance() is in degrees of the arm, not in counts of the motor.
        motor.setDistancePerPulse(DEGREES_PER_COUNT);
    }

    /** How far the arm has turned since the program started. */
    public double getAngleDegrees() {
        return motor.getDistance();
    }

    public void setPower(double power) {
        motor.set(power);
    }
}
