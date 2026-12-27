SOUL - local image and character generator

FIRST TIME
1. Run "1 - Install Engine.bat". It installs SwarmUI into the engine folder.
   On the page that opens: choose "ComfyUI (Local)" as the backend and no model.
2. When the page says it is finished, close the SwarmUI window.
3. Run "2 - Start Soul.bat". Soul opens at http://127.0.0.1:7860
4. Open Setup, check the detected specs, and download the marked model.

EVERY TIME
Run "2 - Start Soul.bat". It starts the engine too. Close both windows to stop.

REFERENCE IMAGES
Edit a picture or keep the same person in a new one. Krea 2 needs two extras:
1. The Identity Edit LoRA. Download it in Setup, or put
   krea2_identity_edit_v1_2.safetensors in SwarmUI's Models\Lora folder.
2. The Krea2Edit extension, in SwarmUI\src\Extensions\Krea2Edit:
   https://github.com/Tim-Dude/Krea2Edit
   Restart SwarmUI after adding it. It builds the extension by itself.
In Create, add an image and write what should change.
A second image puts that person into the first one.

YOUR FILES
data\images     every image you make
data\refs       reference images you added
data\soul.json  characters and settings
Copy the data folder to back everything up.

PRIVACY
Soul answers only on this computer. The internet is used to install the engine
and to download models. SwarmUI has its own settings for updates and network access.

LICENSES
SwarmUI is MIT licensed. Krea 2 has its own license from Krea.
