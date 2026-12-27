# img2agent manual

[简体中文](MANUAL.zh-CN.md) · [日本語](MANUAL.ja.md)

1. [Quick start](#1-quick-start): from the download to the first image
2. [How do I…](#2-how-do-i): one short procedure per task
3. [Troubleshooting](#3-troubleshooting): message, cause, fix
4. [Reference](#4-reference): shortcuts, folders, settings, privacy

Words in **bold** are names you see in the app.

---

## 1. Quick start

### Before you start

| You need | Notes |
|---|---|
| Windows 10 or 11 | |
| ComfyUI on this computer | The desktop app or the portable version. It should already be able to make an image. |
| A model | **Anima**, or an **SDXL** model such as Illustrious or a model based on it. Other model types are not supported. |
| For Anima: text encoder and VAE | `qwen_3_06b_base.safetensors` in ComfyUI's `models/text_encoders`, `qwen_image_vae.safetensors` in `models/vae` |
| For upscaling | `RealESRGAN_x4plus_anime_6B.pth` in ComfyUI's `models/upscale_models` |

img2agent does not download models and does not include any. The app checks these files for you and tells you what is missing and where to put it.

### From download to first image

1. **Download** `img2agent-Setup-<version>.exe` from the [Releases page](../../../releases/latest).
2. **Run it.** The installer is not signed, so Windows SmartScreen shows "Windows protected your PC". Click **More info**, then **Run anyway**. If you would rather not, you can [build the app from source](DEVELOPMENT.md).
3. **Choose the data folder.** At the first start the app asks where to keep its data. **Create in Documents** is fine for most people. Your characters, settings and tests go there; images stay in ComfyUI's output folder.
4. **Follow the list.** Studio shows **Get started**. Each step has a button that does what is needed next, and a check mark when it is done.
   1. **Connect ComfyUI.** If ComfyUI is running, the app finds it. If not, click **Start ComfyUI**, or **Choose program** and pick the file that starts it. For the portable version that is `run_nvidia_gpu.bat`.
   2. **Add a model.** If ComfyUI has a model that fits, click **Use these files**. If something is missing, **Show files** opens a page that says which file goes in which folder.
   3. **Add your first character.** Click **New character**.
      - **From a PNG**: drop an image you made in ComfyUI. The app takes the model, LoRAs, settings and prompt from it. Delete the tags that describe the scene and keep the ones that describe the character.
      - **From a LoRA**: choose a character LoRA. Check the trigger and description, then click **Add**.
      - **Without a LoRA, from the template only**: enough to try a model. Describe the character in your own words.
   4. **Connect an AI agent.** This is optional. You can do it later.
5. **Write a scene.** Click **Generate** on the character to go to Studio. Type what you want to see in the prompt box, for example `sitting, smile, park bench, autumn`.
6. **Press Ctrl+Enter**, or click **Generate**. Your image appears in the middle, and every image you make stays in the strip below.

![Studio: the scene prompt on the left, the generated image in the middle, recent images in the strip below](images/studio.png)

### Three ideas that explain the rest

- **Base prompt and scene.** A character has a base prompt: quality tags, LoRA trigger, hair, eyes. In Studio you only write the scene. The app joins the two and leaves out repeated tags.
- **Variants.** One character can have several variants, for example another outfit, another LoRA or an SDXL version. Each variant has its own model, LoRAs, settings and base prompt.
- **Changes are saved at once.** There is no Save button. Changes to characters can be undone with **Ctrl+Z**, and each character has a **History**.

---

## 2. How do I…

- Images: [generate](#generate-images) · [write prompts](#write-prompts-and-tags) · [upscale](#upscale-an-image) · [variations](#make-variations) · [gallery](#find-an-image)
- Characters: [add](#add-a-character) · [variants](#use-variants) · [LoRA chain](#change-the-lora-chain) · [many at once](#edit-many-characters-at-once) · [templates](#change-a-template)
- Lab: [compare](#compare-characters-loras-or-settings) · [test epochs](#test-the-epochs-of-a-lora-you-trained) · [release](#prepare-the-winner-for-release)
- Setup: [ComfyUI](#connect-comfyui) · [backup](#back-up-and-restore) · [AI agent](#connect-an-ai-agent)

### Generate images

1. In **Studio**, click the character's name to choose another one. The menu next to it chooses the variant.
2. Write the scene in the prompt box.
3. Set the number of images next to **Generate**.
4. Press **Ctrl+Enter**.

You can keep adding jobs while one is running; they wait in the queue.

- **Change settings for this generation only:** click the line with size, steps and CFG, or press **Ctrl+I**. **Reset** goes back. The saved character does not change.
- **Keep the same seed:** click the dice next to **Seed**.
- **Many scenes at once:** turn on **One prompt per line**. A line that starts with `#` is skipped, and `||| 1234` at the end of a line sets its seed.
- **The same scene with several characters:** add them under **Extra characters**.
- **See the final prompt first:** click the eye button. It shows the joined prompt, warnings and the expected time.
- **Stop:** press **Ctrl+.**. The current image is finished first. **Stop now** discards it.
- **Queue:** click the card at the bottom of the sidebar, or press **Ctrl+J**. Drag jobs to change the order. If a job was cut off, **Resume** or **Generate missing** makes only the images that are missing.

### Write prompts and tags

1. Start typing a tag. A list of Danbooru tags appears.
2. Choose with **↑ ↓** and press **Enter** or **Tab**. **Esc** closes the list.

- **Anima** understands tags and English sentences. Put tags first, then a short sentence or two about place and light.
- **SDXL / Illustrious** works best with tags only.
- **Weights** are written `(tag:1.2)`. Anima needs higher values: about 2.0 for a clear effect. The preview warns about values that are too high.
- **Reuse a prompt:** drop a ComfyUI PNG or a `.txt` file on the prompt box, or paste it with **Ctrl+V**. Your last prompts are listed under **Recent prompts**.

### Add a character

**From a PNG** (best if you already have a good image):

1. **Characters › New character › From a PNG**. Drop an image or click to choose one. It must come straight from ComfyUI; images from websites or image editors usually have lost the settings.
2. Enter the name.
3. In **Base prompt**, delete the tags that describe the scene.
4. Click **Add**.

**From a LoRA:**

1. **Characters › New character › From a LoRA**. Choose Anima or SDXL and pick the file.
2. Check **Trigger and character description**. If there is a text file with the same name next to the LoRA, its second line is filled in here. The first line can be the address of the LoRA's page.
3. If you want, set the strength and a **Style LoRA**.
4. Click **Add**.

![The New character window with a LoRA selected and its trigger filled in](images/new-character.png)

If a character with that name exists, **Save as** lets you add the new one as a variant of it. To add a character without a LoRA, click **Without a LoRA, from the template only**.

### Use variants

1. On **Characters**, select the character and click the variant name next to its name.
2. Choose **New variant**, or press **Ctrl+D**. You get a copy of the current variant.
3. Change what should be different: LoRAs, model, size, base prompt.
4. Give it a name under **Names and note**.

The same menu makes a variant the default, turns it into a separate character or deletes it. To join characters that belong together, select them with **Ctrl** or **Shift** and choose **Merge into one character**.

### Change the LoRA chain

1. Select the character and find **LoRA chain** on the right.
2. **Add LoRA** adds one. The list only shows files that fit the model family.
3. Drag the slider to change the strength. The **⋯** button replaces or removes a LoRA, or opens its page. The note button shows its text file.

LoRAs in a folder with "style" in its name (for example `Styles`) are treated as style LoRAs. This lets the app tell a character's own LoRA from a style LoRA.

To try another strength for one generation, use **LoRA and base prompt** in Studio's inspector instead.

### Edit many characters at once

1. On **Characters**, select several with **Ctrl** or **Shift**, or all with **Ctrl+A**.
2. Fill in only the fields you want to change under **Bulk edit**.
3. Read the preview, then click **Apply to … variants**. You can undo it as one change.

![Characters: the list grouped by series, with the selected character's settings and LoRA chain on the right](images/characters.png)

### Upscale an image

1. Select the image and click **Upscale**. For a file that is not in the app, drop it on the large image in Studio.
2. Choose a method:
   - **Enlarge**: bigger and cleaner, nothing is redrawn.
   - **Hires fix**: also redraws the image, so it gains detail.
   - **Fix face**: redraws only the face. Needs the ComfyUI Impact Pack and Impact Subpack.
3. Choose the scale. For **Hires fix** and **Fix face** you can also set the strength; 0.3 to 0.5 is a good range.
4. Click **Start upscale**.

In the viewer, drag the line in the image to compare before and after. **Hires fix** and **Fix face** only work on images made with ComfyUI.

### Make variations

1. Select an image you like and click **Variations**.
2. Choose **Very similar**, **Similar** or **Free** and the number of images.
3. Click **Generate … variations**.

To change the scene instead, choose **More › Open in Studio**. This brings back the character, prompt, seed and settings of the image, and you can edit them.

### Find an image

1. Open **Gallery**. It shows ComfyUI's output folder, including subfolders and images made without this app.
2. Type in **Search prompts**. Separate several words with commas: `red dress, rain`.
3. Narrow it down by character, folder, date, type or **Favorites**.
4. Press **Space** or double-click to open an image. **F** marks it as a favorite.

![Gallery: images in rows, with search and filters at the top](images/gallery.png)

Marking a favorite adds `FAV` to the file name, so you can also see it in File Explorer. The app never deletes images; use **Show in folder** and delete the file there.

### Change a template

A template holds the starting settings for new characters and for epoch tests. There is one for Anima and one for SDXL.

1. Open **Settings › Templates** and choose the family.
2. Change model, size, steps, CFG, sampler or prompts. Or click **Copy from character** to take the settings of a character that works well.
3. **Revert** brings back the previous state.

Characters you already have do not change.

If ComfyUI does not have a file the template uses, **Settings › ComfyUI › Check setup** offers another one that fits.

### Compare characters, LoRAs or settings

1. Open **Lab** and choose at the top:
   - **Characters**: characters and LoRA files side by side
   - **Setting sweep**: one character with several values of one setting, for example LoRA strength 0.7, 0.85 and 1
2. Add the columns on the left.
3. Check the prompts to use. They have fixed seeds, so differences come from the settings and not from chance. You can also write your own, one per line.
4. Click **Generate … images**.
5. Click a cell to see it large, or **Focus** (**F11**) to go through all of them. Use the arrow keys to move, **S** to pin an image and compare it with the next ones, **F** for finalist and **X** to eliminate a column.
6. If there is exactly one finalist, a bar at the bottom lets you save it: **Apply to …** changes the character, **Save as a new variant** keeps both.

![Lab: a grid with one column per value and one row per prompt](images/compare.png)

**Add to test** on a character or image collects columns and prompts for you. The **⋯** button starts a new grid or saves the grid as one image. The Lab keeps the current grid and the one before it.

The line above the grid tells you if the comparison is fair. If it says that settings differ or a LoRA was not loaded, click **Generate again**.

### Test the epochs of a LoRA you trained

This helps you find the best epoch of a training run.

**Prepare once:**

1. Copy the epoch files into a folder inside ComfyUI's LoRA folder. The default name is `LoRA Test`. You can choose another under **Settings › Folders › Training epochs**.
2. If you still have the training images with their caption files (`.txt`), choose their parent folder under **Datasets**. This allows the fidelity test.

**Set up** (**Lab › Epoch test**):

3. Choose the training at the top. Epochs of the same run are grouped by themselves.
4. Select epochs and LoRA strengths. The last four epochs are selected at first.
5. Choose what to test:
   - **Fidelity**: does it look like the training images? Select some images, or let the app pick random ones.
   - **Flexibility**: does it follow new prompts?
   - **Overfit**: does it repeat its training images when only the trigger is given?
6. Check **Trigger** and **Base prompt** at the bottom.
7. Read on the right how many images it will make and how long it will take. Click **Start test**.

![Epoch test, Setup step: epochs, strengths and test groups on the left, number of images and time on the right](images/epoch-setup.png)

**Compare without seeing the names:**

8. When the images are ready, click **Review images**, then **Blind comparison**.
9. Each row shows the same prompt from every epoch, without names and in random order. Click the best image or press its number. **E** means equal, **Backspace** goes back. If you close it, you can continue later.
10. At the end you see the scores. Click **Go to Decide**.

![Blind comparison: numbered images without names, and the question Which one is best?](images/blind.png)

**Decide:**

11. A score such as `7/10` means that the epoch won 7 of the 10 rows it was shown in.
12. Mark finalists with the flag. With two or more, **Start final round** tries only those with new seeds.
13. Click **Choose** on the winner.

New epochs that you add to the folder later are marked with a dot. **Add and start** generates only the missing images.

### Prepare the winner for release

1. In **Decide**, scroll to **Prepare release**.
2. Enter the file name and choose the **LoRA folder** where it should stay.
3. Check the recommended strength and the trigger.
4. Click **Prepare release**. The app copies the file under its new name to that folder and to `Releases` in the data folder. The original stays where it is.
5. Click **Add as a character** to use it in Studio.

The app warns you if something is not certain, for example if images were made without the LoRA. It uploads nothing. An AI agent can read the facts about the release and help you write its page.

### Connect ComfyUI

The app looks for ComfyUI on this computer by itself, at the ports 8188 (portable version) and 8000 (desktop app). If the sidebar says **ComfyUI not running**:

1. Click **Start** in the sidebar. This works if the desktop app is installed or you have already chosen the program.
2. If it does not, open **Settings › ComfyUI** and choose the file that starts ComfyUI under **Program**. It can be an `.exe`, a shortcut or a `.bat` file such as `run_nvidia_gpu.bat`.
3. If your ComfyUI uses another port, enter it under **Address**, for example `127.0.0.1:8190`, and click **Test**. Leave the field empty to go back to automatic.
4. Read the list under **Check setup**. It shows ComfyUI, the folders and the model files, with a button next to what needs work. **Optional** items are only needed for some functions.

The output and LoRA folders are found by themselves once ComfyUI has answered. If they are wrong, choose them in **Settings › Folders**.

### Back up and restore

The app makes a backup once a day and when it closes, if something changed. It contains characters, settings, tests, history and notes, but no images or LoRA files.

**Restore:**

1. Open **Settings › Backup**.
2. Click **Restore** next to a date. The current state is backed up first.

**Keep a copy online** (optional; needs [Git for Windows](https://git-scm.com/download/win)):

1. Create a **private** repository, for example on GitHub.
2. Enter its address under **Git repository** and click **Test**. A sign-in window may open the first time.
3. Click **Send now**. Later backups are sent by themselves.

The app refuses to send anything if the repository is public. On a new computer, enter the same address and click **Restore…**.

To undo a single change, use **Recent changes** on the same page or **History** on the character.

### Connect an AI agent

An agent can write prompts, generate images, add characters and run comparisons. Its jobs appear in the same queue and are marked with its name. First check that **Settings › AI agents › Agent access** is on.

![Settings, AI agents: access, approval limit, agent folder and MCP configuration](images/agents.png)

**With an agent that works in folders** (Claude Code, Codex, Gemini CLI and similar):

1. Click **Open agent folder** and copy the path.
2. Open that folder in your agent. It finds the instructions by itself.
3. Ask for something: "Make four images of Alice at the beach, in the evening."

**With an app that supports MCP** (Claude Desktop and similar):

1. Click **Copy configuration**.
2. Paste it into the MCP settings of that app and restart it.
3. Ask for something. The app offers six tools: status, character, generate, result, release and guide.

**What it may do:**

- **Images without approval** (10 at first): a larger job is refused until you agree. If you ask for a larger number in the chat, the agent can confirm that itself; it can also send the job to the queue, where you click **Approve**.
- **Can add and edit characters** and **Can change templates**: turn them on or off. Every change is in the history.
- Agents can never delete characters.
- To give an agent lasting instructions, write them under **Note for the AI agent** on the character, or in a file `user.md` in the `notes` folder of the data folder.

If you move or reinstall the app, open it once so that the command and the agent folder are updated, and copy the MCP configuration again.

---

## 3. Troubleshooting

Messages appear at the top of the window. Hold the mouse over one to read all of it. If you cannot generate at all, start with **Settings › ComfyUI › Check setup**. An agent can run the same check with `img2agent setup`.

| Message or problem | Cause | Fix |
|---|---|---|
| **ComfyUI not running**, "No running ComfyUI was found on this computer …" | ComfyUI is closed, or it uses another port | Click **Start**. If ComfyUI is already open, enter its address in **Settings › ComfyUI › Address** |
| "ComfyUI does not answer at …" | An address is set, but nothing answers there | Start ComfyUI, or click **Find automatically** |
| "ComfyUI's executable was not found." | The app does not know which file starts ComfyUI | Choose it under **Settings › ComfyUI › Program**, or start ComfyUI yourself |
| "ComfyUI did not answer within … seconds; check its window." | ComfyUI is slow to start or stopped with an error | Look at ComfyUI's own window, then try again |
| "Unexpected answer from …; is it the address of ComfyUI?" | Another program uses that address | Correct the address, or clear it to find ComfyUI automatically |
| "ComfyUI does not have this value for …" | A model, sampler or LoRA in the character does not exist in ComfyUI | Choose another one on the character. For new characters, also change it in **Settings › Templates** |
| "The template uses …, which ComfyUI does not have." | New characters would start with a model you do not have | Click **Use this file** if another one is offered, or follow **Download page** |
| "… is another computer." | The app is made for a ComfyUI on this computer | Use a local ComfyUI. To try it anyway, share that computer's output and LoRA folders and choose both in **Settings › Folders** |
| **The model file is missing**, **File not found**, **File was moved** | A model or LoRA was moved, renamed or deleted | Click **Fix** or **Repair**. If the file was renamed, choose it again |
| "'…' uses Anima, but this LoRA belongs to SDXL …" (or the other way round) | LoRAs only work with the model family they were trained for | Choose a LoRA of the same family |
| "The PNG has no ComfyUI metadata …" | The image was edited, converted or downloaded from a website that removes it | Use the original file from ComfyUI's output folder |
| "The connection to ComfyUI was lost …", **… images paused** | ComfyUI was closed or crashed | Start ComfyUI and click **Resume** |
| "The generation did not finish within … seconds (timeout)." | The image took longer than the limit | Raise **Settings › Generation › Time limit per image** |
| "Generation error (…)" with "out of memory" | The graphics card has too little memory | Use a smaller size or scale, and close other programs that use the card |
| "The upscale model is missing: …" | A file for upscaling is not installed | Put it in ComfyUI's `models/upscale_models` folder and restart ComfyUI |
| "FaceDetailer is missing …", "The face detector is missing …" | **Fix face** needs two node packs | Install ComfyUI Impact Pack and Impact Subpack in ComfyUI Manager, then restart ComfyUI |
| **LoRA not loaded in … cells** | The file does not fit the model or is damaged | Check the file and its family, then **Generate again** |
| **LoRA not verified in … cells** | The app could not see whether ComfyUI loaded the LoRA. This is not an error | **Generate again** if you want to be sure |
| **No epoch files in the training folder** | The folder is empty or a different one is set | See **Settings › Folders › Training epochs**. It must be inside the LoRA folder |
| **The data folder is missing** (at start) | The folder was moved, renamed, or its drive is not connected | Connect the drive and click **Try again**, or choose the folder's new place |
| "Could not open or write …" | A sync or backup program is using the file | Close that program and try again |
| "This Git repository is public … Nothing was sent." | Backups are only sent to private repositories | Make the repository private |
| "Agent access is off." | Agents are turned off | Turn on **Settings › AI agents › Agent access** |
| The agent does not find `img2agent` | It was opened in another folder | Open the agent folder from **Settings › AI agents** |
| **The engine is not running.** | The background part of the app stopped | Click **Try again**. **Show log** opens the folder with the details |
| The window closed but the app still runs | It stays in the tray so that jobs can finish | Right-click the tray icon and choose **Quit** |

If this does not help, open an issue with the exact message. The log is at **Settings › Appearance › Log**. It can contain file and folder names, so read it before you share it.

---

## 4. Reference

### Shortcuts

**Everywhere**

| Keys | Action |
|---|---|
| Ctrl+K | Find characters, actions and settings |
| Ctrl+1 … Ctrl+5 | Studio, Characters, Lab, Gallery, Settings |
| Ctrl+, | Settings |
| Ctrl+P | Choose a character in Studio |
| Ctrl+F | Search characters, or prompts in Gallery |
| Ctrl+J | Queue |
| Ctrl+. | Stop generating |
| Ctrl+Z, Ctrl+Shift+Z | Undo and redo a change to a character |
| Ctrl+I | Inspector |
| Ctrl+B | Sidebar |

**Studio**

| Keys | Action |
|---|---|
| Ctrl+Enter | Generate |
| ← → | Previous, next image |
| Space, F11 | Show large, full screen |
| Ctrl+V | Paste an image or a prompt file |

**Characters**

| Keys | Action |
|---|---|
| Enter | Generate with this character |
| Ctrl+D | New variant |
| Ctrl+A | Select all |
| Delete | Delete (can be undone) |
| Letters | Jump to a name |

**Viewer** (**?** shows this list in the app)

| Keys | Action |
|---|---|
| ← → ↑ ↓ | Move between images |
| 1, 2, T | Single, side by side, grid (Lab only) |
| S | Pin this image and compare |
| Space (hold) | Swap with the pinned image |
| O | Original training image (epoch test) |
| Z, 0, mouse wheel | Actual pixels, fit, zoom |
| F | Favorite (Gallery) or finalist (Lab) |
| X, N | Eliminate, note (Lab) |
| Esc | Close |

**Blind comparison:** 1 to 9 choose, E equal, Backspace back, Esc close and continue later.

### Where files are

| What | Where |
|---|---|
| Images | ComfyUI's output folder. The file name starts with the character's name |
| Data folder | `Documents\img2agent`, or the folder you chose. See **Settings › Folders › img2agent data** |
| Characters, settings, tests | `data` in the data folder |
| Backups | `backups` in the data folder |
| Released LoRAs | `Releases` in the data folder |
| Your notes for agents | `notes` in the data folder |
| Agent files and temporary images | `workspace` in the data folder |
| Log | `cache\engine.log` in the data folder |
| Gallery index and thumbnails | `.img2agent` in your user folder. Can be deleted while the app is closed; it is made again |

To move the data folder, quit the app, move the folder in File Explorer and start the app. It asks where the folder is now.

Uninstalling the app does not delete the data folder.

### Settings

| Section | What you find there |
|---|---|
| **ComfyUI** | Status, restart, address, program, start automatically when generating, setup check |
| **Folders** | Output, LoRAs, training epochs, LoRAs to try, datasets, saved grids, data folder |
| **Generation** | Live preview, notifications, time limit per image, stop after a number of errors in a row |
| **Templates** | Starting settings for Anima and SDXL |
| **Backup** | Restore points, online backup, recent changes |
| **AI agents** | Access, limits, agent folder, MCP |
| **Appearance** | Language, theme, thumbnail cache, version, log |

**LoRAs to try** is a folder inside the LoRA folder for files you have just downloaded. The Lab lists them first.

### Privacy

- There is no account, no telemetry and no update check.
- The app runs on your computer and talks to your ComfyUI. Other computers cannot connect to it.
- The only thing it ever sends to the internet is the optional Git backup. It contains your characters, prompts, history and notes. The app checks first that the repository is not public and refuses if it is.
- If you connect an AI agent, the agent reads the prompts, notes and images it needs for your request. What its provider does with them is up to that provider.
- Images made by ComfyUI contain their prompt and settings. Remember this before you share an original file.
