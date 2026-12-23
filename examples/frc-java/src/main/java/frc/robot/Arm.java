package frc.robot;

import com.ctre.phoenix6.configs.TalonFXConfiguration;
import com.ctre.phoenix6.hardware.TalonFX;
import edu.wpi.first.math.util.Units;
import frc.robot.Constants.ArmConstants;

/** The arm: one motor that turns it through gears. */
public class Arm implements AutoCloseable {
  final TalonFX motor = new TalonFX(ArmConstants.kMotorCanId);

  public Arm() {
    TalonFXConfiguration configuration = new TalonFXConfiguration();
    // The ratio from the CAD. From here on, the motor's position is in turns of the arm, not of the motor.
    // With a wrong ratio every angle is wrong, and nothing reports an error.
    configuration.Feedback.SensorToMechanismRatio = ArmConstants.kGearRatio;
    motor.getConfigurator().apply(configuration);
  }

  /** How far the arm has turned since the motor was switched on. */
  public double getAngleDegrees() {
    return Units.rotationsToDegrees(motor.getPosition().refresh().getValueAsDouble());
  }

  public void setVolts(double volts) {
    motor.setVoltage(volts);
  }

  @Override
  public void close() {
    motor.close();
  }
}
