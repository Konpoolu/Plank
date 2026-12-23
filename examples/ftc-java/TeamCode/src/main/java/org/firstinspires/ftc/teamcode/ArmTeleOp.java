package org.firstinspires.ftc.teamcode;

import com.qualcomm.robotcore.eventloop.opmode.TeleOp;
import com.seattlesolvers.solverslib.command.CommandOpMode;
import com.seattlesolvers.solverslib.command.RunCommand;
import com.seattlesolvers.solverslib.gamepad.GamepadEx;
import org.firstinspires.ftc.teamcode.Constants.OperatorConstants;

/** The left stick of the first gamepad turns the arm, and the Driver Station shows its angle. */
@TeleOp(name = "Arm (Plank example)")
public class ArmTeleOp extends CommandOpMode {
    private Arm arm;

    @Override
    public void initialize() {
        arm = new Arm(hardwareMap);
        GamepadEx driver = new GamepadEx(gamepad1);
        arm.setDefaultCommand(
                new RunCommand(() -> arm.setPower(driver.getLeftY() * OperatorConstants.MAX_ARM_POWER), arm));
    }

    @Override
    public void run() {
        super.run();
        telemetry.addData("Arm angle (degrees)", arm.getAngleDegrees());
        telemetry.update();
    }
}
