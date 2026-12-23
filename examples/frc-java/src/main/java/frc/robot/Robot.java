package frc.robot;

import edu.wpi.first.wpilibj.TimedRobot;
import edu.wpi.first.wpilibj.XboxController;
import edu.wpi.first.wpilibj.smartdashboard.SmartDashboard;
import frc.robot.Constants.ArmConstants;
import frc.robot.Constants.OperatorConstants;

/** Moves the arm with the left stick and shows its angle. */
public class Robot extends TimedRobot {
  private final Arm arm = new Arm();
  private final XboxController controller = new XboxController(OperatorConstants.kControllerPort);

  public Robot() {
    System.out.printf("Arm gear ratio %.4g:1. One motor turn moves the arm %.4g degrees.%n",
        ArmConstants.kGearRatio, 360 / ArmConstants.kGearRatio);
  }

  @Override
  public void robotPeriodic() {
    SmartDashboard.putNumber("Arm angle (degrees)", arm.getAngleDegrees());
  }

  @Override
  public void teleopPeriodic() {
    arm.setVolts(-controller.getLeftY() * OperatorConstants.kMaxArmVolts);
  }

  @Override
  public void disabledInit() {
    arm.setVolts(0);
  }
}
