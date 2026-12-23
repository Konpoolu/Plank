package frc.robot;

/**
 * Every number about the machine. Each comes from Plank, project "demo", with its place and CAD version beside it.
 * Claude Code writes and updates this file; see CLAUDE.md.
 */
public final class Constants {
  private Constants() {}

  public static final class ArmConstants {
    private ArmConstants() {}

    /** CAN ID. Plank: CAD.md > Motors > Named motors, v0001. */
    public static final int kMotorCanId = 5;

    /**
     * Motor turns per turn of the arm, worked out from the gears: 10T -> 60T.
     * Plank: CAD.md > Motors > Named motors, v0001.
     */
    public static final double kGearRatio = 6.0;
  }

  // The lift is left out. Its ratio is 12:1, but Plank has no CAN ID for it: "there is no parameter
  // 'MOTOR_LIFT_PORT'" (CAD.md > Motors > Named motors, v0001).

  public static final class OperatorConstants {
    private OperatorConstants() {}

    /** USB port of the controller on the driver's computer. Not about the machine, so not from Plank. */
    public static final int kControllerPort = 0;

    /** The most that the stick may give the arm's motor. Chosen for this example, not from Plank. */
    public static final double kMaxArmVolts = 3.0;
  }
}
