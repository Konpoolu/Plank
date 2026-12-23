package frc.robot;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import edu.wpi.first.hal.HAL;
import edu.wpi.first.wpilibj.Timer;
import frc.robot.Constants.ArmConstants;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

/** Turns a simulated motor and asks the arm for its angle. */
class ArmTest {
  /** The simulated motor reports steps of 1/2048 turn, which is 0.18 degrees. */
  private static final double kTolerance = 0.2;

  private Arm arm;

  @BeforeEach
  void start() {
    assertTrue(HAL.initialize(500, 0));
    arm = new Arm();
  }

  @AfterEach
  void stop() {
    arm.close();
  }

  private double angleAfter(double motorTurns) {
    arm.motor.getSimState().setSupplyVoltage(12);
    arm.motor.getSimState().setRawRotorPosition(motorTurns);
    Timer.delay(0.2); // the simulated motor reports its position only now and then
    return arm.getAngleDegrees();
  }

  @Test
  void theArmTurnsOnceWhenTheMotorHasTurnedAsOftenAsTheGearRatioSays() {
    assertEquals(360, angleAfter(ArmConstants.kGearRatio), kTolerance);
  }

  @Test
  void oneTurnOfTheMotorIsOnlyAPartOfATurn() {
    double angle = angleAfter(1);
    System.out.printf("One motor turn moves the arm %.4g degrees%n", angle);
    assertEquals(360 / ArmConstants.kGearRatio, angle, kTolerance);
  }
}
