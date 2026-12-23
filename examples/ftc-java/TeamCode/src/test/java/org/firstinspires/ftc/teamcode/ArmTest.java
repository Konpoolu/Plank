package org.firstinspires.ftc.teamcode;

import static org.junit.Assert.assertEquals;

import com.seattlesolvers.solverslib.hardware.motors.Motor;
import org.firstinspires.ftc.teamcode.Constants.ArmConstants;
import org.junit.Test;

/** Runs on the computer, without a robot: ./gradlew :TeamCode:testDebugUnitTest */
public class ArmTest {
    /** Fails if Arm leaves the gear ratio out: then the arm would turn as far as the motor. */
    @Test
    public void oneTurnOfTheMotorTurnsTheArmByOneTurnOverTheRatio() {
        double counts = ArmConstants.ENCODER_COUNTS_PER_MOTOR_TURN;
        assertEquals(360.0 / ArmConstants.GEAR_RATIO, counts * Arm.DEGREES_PER_COUNT, 1e-9);
    }

    @Test
    public void theEncoderCountsAreTheOnesOfTheMotorNamedBeside() {
        assertEquals(Motor.GoBILDA.BARE.getCPR(), ArmConstants.ENCODER_COUNTS_PER_MOTOR_TURN, 0.0);
    }
}
