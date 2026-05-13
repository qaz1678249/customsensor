# Tactile sensor user manual

1. Connect the USB-C port on the board to the computer.
2. Check the port name by running:
   ```bash
   ls /dev/tty*
   ```
   Typically, it should be `/dev/ttyACM0`, or `/dev/ttyACM1` for a second sensor.
3. Grant permissions to the port (replace `/dev/ttyACM0` with your actual port if different):
   ```bash
   sudo chmod 777 /dev/ttyACM0
   ```
4. Install the Python dependencies:
   ```bash
   python -m pip install -r requirements.txt
   ```
5. Run the Python stream receiver script (replace `/dev/ttyACM0` with your actual port if different):
   ```bash
   python receive_a31301_stream.py --port /dev/ttyACM0
   ```
6. Go to the screen of the board, follow **step 1** in the picture: select **sensor** and right-push the button.

   ![Step 1 - select sensor](pics/step1.jpg)

7. Follow **step 2** in the picture: select **stream** and right-push the button.

   ![Step 2 - select stream](pics/step2.jpg)

8. The script `receive_a31301_stream.py` should start to print out the raw sensor values in real time.
