package org.firstinspires.ftc.teamcode;

/**
 * Every number about the machine. Each comes from Plank, project "demo", with its place and CAD version beside it.
 * Claude Code writes and updates this file; see CLAUDE.md.
 */
public final class Constants {
    private Constants() {}

    public static final class ArmConstants {
        private ArmConstants() {}

        /**
         * The motor's name in the robot configuration on the Driver Station: Plank's name for it, ARM, in small
         * letters. FTC code finds a motor by this name, so the CAD's port (5) is not needed here.
         * Plank: CAD.md > Motors > Named motors, v0001.
         */
        public static final String MOTOR_NAME = "arm";

        /**
         * Motor turns per turn of the arm, worked out from the gears: 10T -> 60T.
         * Plank: CAD.md > Motors > Named motors, v0001.
         */
        public static final double GEAR_RATIO = 6.0;

        /**
         * Encoder counts for one turn of the motor's own shaft. Not from Plank: the CAD calls the motor only
         * "Example Motor". 28 is goBILDA's bare motor, as SolversLib's Motor.GoBILDA.BARE gives it. Chosen for
         * this example: use your motor's.
         */
        public static final double ENCODER_COUNTS_PER_MOTOR_TURN = 28.0;
    }

    // The lift is left out. Its ratio is 12:1, but Plank has no port for it: "there is no parameter
    // 'MOTOR_LIFT_PORT'" (CAD.md > Motors > Named motors, v0001), so the designers have not named its motor yet.

    // Pedro Pathing's constants are left out. Plank has none of them for this robot: no drive motor is named
    // (CAD.md > Motors > Named motors, v0001), "Not given: no parameter in this CAD describes a wheel"
    // (CAD.md > Wheels, v0001), and the only mount is the camera, not the odometry pods (CAD.md > Mounts, v0001).

    public static final class OperatorConstants {
        private OperatorConstants() {}

        /** The most power that the stick may give the arm's motor, from 0 to 1. Chosen for this example. */
        public static final double MAX_ARM_POWER = 0.3;
    }
}
