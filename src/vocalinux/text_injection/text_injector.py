"""
Text injection module for Vocalinux.

This module is responsible for injecting recognized text into the active
application, supporting both X11 and Wayland environments.
"""

import logging
import os
import shutil
import subprocess
import time
from enum import Enum
from typing import Optional  # noqa: F401

from .ibus_engine import (
    IBusTextInjector,
    is_ibus_active_input_method,
    is_ibus_available,
    is_ibus_daemon_running,
)

logger = logging.getLogger(__name__)


class DesktopEnvironment(Enum):
    """Enum representing the desktop environment."""

    X11 = "x11"
    X11_IBUS = "x11-ibus"  # X11 with IBus engine (preferred for non-US layouts)
    WAYLAND = "wayland"
    WAYLAND_XDOTOOL = "wayland-xdotool"  # Wayland with XWayland fallback
    WAYLAND_IBUS = "wayland-ibus"  # Wayland with IBus engine (preferred)
    UNKNOWN = "unknown"


class TextInjector:
    """
    Class for injecting text into the active application.

    This class handles the injection of text into the currently focused
    application window, supporting both X11 and Wayland environments.
    """

    def __init__(self, wayland_mode: bool = False):
        """
        Initialize the text injector.

        Args:
            wayland_mode: Force Wayland compatibility mode
        """
        self._ibus_injector: Optional[IBusTextInjector] = None
        self.environment = self._detect_environment()

        # Force Wayland mode if requested
        if wayland_mode and self.environment == DesktopEnvironment.X11:
            logger.info("Forcing Wayland compatibility mode")
            self.environment = DesktopEnvironment.WAYLAND

        logger.info(f"Using text injection for {self.environment.value} environment")

        # Check for required tools
        self._check_dependencies()

        # Test if wtype actually works in this environment
        if (
            self.environment == DesktopEnvironment.WAYLAND
            and hasattr(self, "wayland_tool")
            and self.wayland_tool == "wtype"
        ):
            try:
                # Try a test with wtype
                result = subprocess.run(
                    ["wtype", "test"], stderr=subprocess.PIPE, text=True, check=False
                )
                error_output = result.stderr.lower()
                if (
                    "compositor does not support" in error_output
                    or result.returncode != 0
                ):
                    logger.warning(
                        "Wayland compositor does not support virtual "
                        f"keyboard protocol: {error_output}"
                    )
                    if shutil.which("xdotool"):
                        logger.info(
                            "Automatically switching to XWayland fallback with xdotool"
                        )
                        self.environment = DesktopEnvironment.WAYLAND_XDOTOOL
                    else:
                        logger.error("No fallback text injection method available")
            except Exception as e:
                logger.warning(f"Error testing wtype: {e}, will try to use it anyway")

        # Verify XWayland fallback works - perform a test injection
        if self.environment == DesktopEnvironment.WAYLAND_XDOTOOL:
            logger.info("Testing XWayland text injection fallback")
            try:
                # Wait a moment to ensure any error messages are displayed before test
                time.sleep(0.5)
                # Try xdotool in more verbose mode for better diagnostics
                self._test_xdotool_fallback()
            except Exception as e:
                logger.error(f"XWayland fallback test failed: {e}")

    def stop(self) -> None:
        """
        Clean up resources and restore previous state.

        Call this when shutting down Vocalinux.
        """
        if self._ibus_injector:
            logger.info("Stopping IBus text injector")
            self._ibus_injector.stop()
            self._ibus_injector = None

    def _detect_environment(self) -> DesktopEnvironment:
        """
        Detect the current desktop environment (X11 or Wayland).

        Returns:
            The detected desktop environment
        """
        session_type = os.environ.get("XDG_SESSION_TYPE", "").lower()
        if session_type == "wayland":
            return DesktopEnvironment.WAYLAND
        elif session_type == "x11":
            return DesktopEnvironment.X11
        else:
            # Try to detect based on other methods
            if "WAYLAND_DISPLAY" in os.environ:
                return DesktopEnvironment.WAYLAND
            elif "DISPLAY" in os.environ:
                return DesktopEnvironment.X11
            else:
                logger.warning(
                    "Could not detect desktop environment, defaulting to X11"
                )
                return DesktopEnvironment.X11

    def _check_dependencies(self):
        """Check for the required tools for text injection."""
        # Prefer IBus on both X11 and Wayland - it sends Unicode directly,
        # bypassing keyboard layout issues entirely
        if is_ibus_available():
            # Check if IBus is the active input method (not just installed)
            # This is important because IBus may be installed but not being used,
            # e.g., when the user has configured ydotool or Fcitx instead
            if not is_ibus_active_input_method():
                logger.info(
                    "IBus is installed but not the active input method. "
                    "Falling back to alternative text injection method."
                )
            # Check if ibus-daemon is running before attempting setup
            elif not is_ibus_daemon_running():
                logger.info(
                    "IBus daemon not running. This is normal on some desktop environments "
                    "(e.g., KDE Plasma). Using alternative text injection method. "
                    "For IBus setup, see: https://github.com/jatinkrmalik/vocalinux/wiki/IBus-Setup"
                )
            else:
                try:
                    self._ibus_injector = IBusTextInjector(auto_activate=True)
                    if self.environment == DesktopEnvironment.X11:
                        self.environment = DesktopEnvironment.X11_IBUS
                    else:
                        self.environment = DesktopEnvironment.WAYLAND_IBUS
                    logger.info(
                        f"Using IBus for {self.environment.value} text injection (best compatibility)"
                    )
                    return
                except Exception as e:
                    logger.warning(
                        f"IBus initialization failed: {e}, trying alternatives"
                    )
        if self.environment == DesktopEnvironment.X11:
            # Check for xdotool
            if not shutil.which("xdotool"):
                logger.error(
                    "xdotool not found. Please install it with: sudo apt install xdotool"
                )
                raise RuntimeError("Missing required dependency: xdotool")
        else:
            # Fallback: Check for wtype or ydotool for Wayland
            wtype_available = shutil.which("wtype") is not None
            ydotool_available = shutil.which("ydotool") is not None
            xdotool_available = shutil.which("xdotool") is not None

            if ydotool_available:
                # Verify ydotoold daemon is running before selecting ydotool
                try:
                    subprocess.run(
                        ["ydotool", "type", ""],
                        check=True,
                        stderr=subprocess.PIPE,
                        timeout=2,
                    )
                    self.wayland_tool = "ydotool"
                    logger.info(f"Using {self.wayland_tool} for Wayland text injection")
                except (
                    subprocess.CalledProcessError,
                    subprocess.TimeoutExpired,
                    FileNotFoundError,
                ):
                    if wtype_available:
                        self.wayland_tool = "wtype"
                        logger.info(
                            f"Using {self.wayland_tool} for Wayland text injection (ydotoold not running)"
                        )
                    else:
                        logger.warning("ydotool found but ydotoold daemon not running")
            elif wtype_available:
                self.wayland_tool = "wtype"
                logger.info(f"Using {self.wayland_tool} for Wayland text injection")
            elif xdotool_available:
                # Fallback to xdotool with XWayland
                self.environment = DesktopEnvironment.WAYLAND_XDOTOOL
                logger.info(
                    "No native Wayland tools found. Using xdotool with XWayland as fallback"
                )
            else:
                logger.error(
                    "No text injection tools found. Please install one of:\n"
                    "- IBus (recommended, usually pre-installed)\n"
                    "- wtype: sudo apt install wtype (GNOME/Sway)\n"
                    "- ydotool: sudo apt install ydotool (works on all Wayland compositors)\n"
                    "- xdotool: sudo apt install xdotool (X11/XWayland only)\n"
                    "\n"
                    "For KDE Plasma Wayland users: wtype is not supported. "
                    "Install ydotool or wl-copy for clipboard fallback:\n"
                    "  sudo apt install ydotool\n"
                    "  sudo systemctl enable --now ydotoold\n"
                    "Or for clipboard fallback: sudo apt install wl-copy"
                )
                raise RuntimeError("Missing required dependencies for text injection")

    def _test_xdotool_fallback(self):
        """Test if xdotool is working correctly with XWayland."""
        try:
            # Get the DISPLAY environment variable for XWayland
            xwayland_display = os.environ.get("DISPLAY", ":0")
            logger.debug(f"Using DISPLAY={xwayland_display} for XWayland")

            # Try using xdotool with explicit DISPLAY setting
            test_env = os.environ.copy()
            test_env["DISPLAY"] = xwayland_display

            # Check if we can get active window (less intrusive test)
            window_id = subprocess.run(
                ["xdotool", "getwindowfocus"],
                env=test_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )

            if window_id.returncode != 0 or "failed" in window_id.stderr.lower():
                logger.warning(f"XWayland detection test failed: {window_id.stderr}")
                # Try to force XWayland environment more explicitly
                test_env["GDK_BACKEND"] = "x11"
            else:
                logger.debug("XWayland test successful")
        except Exception as e:
            logger.error(f"Failed to test XWayland fallback: {e}")

    def _try_recover_from_fallback(self):
        """
        Try to recover from xdotool fallback mode by re-checking for better tools.

        This allows switching to ydotool if the daemon was started after initial detection,
        or to wtype if the compositor now supports virtual keyboard.

        Returns:
            True if a better tool was found and environment was updated, False otherwise
        """
        if self.environment != DesktopEnvironment.WAYLAND_XDOTOOL:
            return False

        logger.info("Checking for better Wayland text injection tools...")

        # Check for ydotool with daemon running
        if shutil.which("ydotool"):
            try:
                subprocess.run(
                    ["ydotool", "type", ""],
                    check=True,
                    stderr=subprocess.PIPE,
                    timeout=2,
                )
                self.wayland_tool = "ydotool"
                self.environment = DesktopEnvironment.WAYLAND
                logger.info("Recovered to ydotool - ydotoold daemon is now running")
                return True
            except (
                subprocess.CalledProcessError,
                subprocess.TimeoutExpired,
                FileNotFoundError,
            ):
                logger.debug("ydotool available but daemon not running")

        # Check for wtype with compositor support
        if shutil.which("wtype"):
            try:
                result = subprocess.run(
                    ["wtype", "test"],
                    stderr=subprocess.PIPE,
                    text=True,
                    check=False,
                )
                error_output = result.stderr.lower()
                if (
                    "compositor does not support" not in error_output
                    and result.returncode == 0
                ):
                    self.wayland_tool = "wtype"
                    self.environment = DesktopEnvironment.WAYLAND
                    logger.info(
                        "Recovered to wtype - compositor now supports virtual keyboard"
                    )
                    return True
            except Exception as e:
                logger.debug(f"Error testing wtype: {e}")

        logger.debug("No better tools available, continuing with xdotool fallback")
        return False

    def _copy_to_clipboard(self, text: str) -> bool:
        """
        Copy text to clipboard.

        This is useful for:
        - Fallback when injection fails on unsupported compositors (like KDE Plasma)
        - Always-on clipboard copy so users can paste recognized text elsewhere

        Args:
            text: The text to copy to clipboard

        Returns:
            True if clipboard copy was successful, False otherwise
        """
        logger.info("Copying text to clipboard")

        # Kill any previous background wl-copy process (from _restore_clipboard) so it
        # releases the clipboard before we register a new offer.
        self._kill_background_wl_copy()

        # Try wl-copy first (Wayland native).
        # Strategy: kill any previous background wl-copy (already done by caller),
        # then launch a new one.  We store the Popen object in _background_wl_copy
        # so the next injection can terminate it before registering a new offer.
        if shutil.which("wl-copy"):
            try:
                proc = subprocess.Popen(
                    ["wl-copy", text],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                )
                # Give wl-copy a moment to register the clipboard offer with the
                # compositor before we try to read / paste it.
                time.sleep(0.05)
                # Check that the process started correctly (it should still be running).
                if proc.poll() is not None and proc.returncode != 0:
                    _, err = proc.communicate(timeout=1)
                    raise subprocess.CalledProcessError(
                        proc.returncode,
                        proc.args,
                        stderr=err.decode(errors="replace") if err else "",
                    )
                self._background_wl_copy = proc
                self._pending_wl_copy = None  # not using paste-once anymore
                logger.info("Text ready in Wayland clipboard via wl-copy")
                return True
            except Exception as e:
                logger.warning(f"wl-copy failed: {e}")

        # Reset pending process if wl-copy was not used
        self._pending_wl_copy = None

        # Try xclip (X11 / XWayland).
        # xclip also keeps running while serving clipboard requests; use -loops 1
        # so it exits after the first paste.
        if shutil.which("xclip"):
            try:
                subprocess.Popen(
                    ["xclip", "-selection", "clipboard", "-loops", "1"],
                    stdin=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                ).communicate(input=text.encode())
                logger.info("Text copied to clipboard using xclip")
                return True
            except Exception as e:
                logger.warning(f"xclip failed: {e}")

        # Try xsel as last resort
        if shutil.which("xsel"):
            try:
                subprocess.run(
                    ["xsel", "--clipboard", "--input"],
                    input=text,
                    check=True,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=5,
                )
                logger.info("Text copied to clipboard using xsel")
                return True
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
                logger.warning(f"xsel failed: {e}")

        logger.warning(
            "Clipboard copy failed. Install wl-copy (Wayland) or xclip/xsel "
            "to enable clipboard functionality."
        )
        return False

    def _get_clipboard_content(self) -> Optional[str]:
        """
        Read the current clipboard content.

        Returns:
            The current clipboard content as a string, or None if unavailable.
        """
        # Try wl-paste first (Wayland native)
        if shutil.which("wl-paste"):
            try:
                result = subprocess.run(
                    ["wl-paste", "--no-newline"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=3,
                )
                if result.returncode == 0:
                    return result.stdout
            except (subprocess.TimeoutExpired, Exception) as e:
                logger.debug(f"wl-paste failed: {e}")

        # Try xclip (X11 / XWayland)
        if shutil.which("xclip"):
            try:
                result = subprocess.run(
                    ["xclip", "-selection", "clipboard", "-o"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=3,
                )
                if result.returncode == 0:
                    return result.stdout
            except (subprocess.TimeoutExpired, Exception) as e:
                logger.debug(f"xclip read failed: {e}")

        # Try xsel as last resort
        if shutil.which("xsel"):
            try:
                result = subprocess.run(
                    ["xsel", "--clipboard", "--output"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=3,
                )
                if result.returncode == 0:
                    return result.stdout
            except (subprocess.TimeoutExpired, Exception) as e:
                logger.debug(f"xsel read failed: {e}")

        logger.debug("Could not read clipboard content")
        return None

    def _inject_with_clipboard(self, text: str) -> bool:
        """
        Inject text by copying it to the clipboard and sending Ctrl+V.

        This method:
        1. Saves the current clipboard content
        2. Copies the recognized text to the clipboard
        3. Sends Ctrl+V to the active window
        4. Restores the previous clipboard content

        Args:
            text: The text to inject

        Returns:
            True if injection was successful, False otherwise
        """
        logger.info("Injecting text via clipboard (Ctrl+V method)")

        # 1. Save current clipboard content
        previous_clipboard = self._get_clipboard_content()
        logger.debug(
            f"Saved clipboard content: '{previous_clipboard[:20]}...'"
            if previous_clipboard and len(previous_clipboard) > 20
            else f"Saved clipboard content: '{previous_clipboard}'"
        )

        # 2. Copy new text to clipboard (launches wl-copy in background via Popen)
        self._pending_wl_copy = None
        if not self._copy_to_clipboard(text):
            logger.error("Failed to copy text to clipboard for injection")
            return False

        # 3. wl-copy needs ~50 ms to register the clipboard offer (already slept in
        #    _copy_to_clipboard); add a tiny extra buffer here.
        time.sleep(0.05)

        # 4. Send Ctrl+V to the active window
        paste_result = self._inject_keyboard_shortcut("ctrl+shift+v")
        if not paste_result:
            logger.error("Failed to send Ctrl+Shift+V after copying text to clipboard")
        else:
            logger.info("Ctrl+Shift+V sent successfully")
            # 5. Wait for the application to process the paste before we
            #    kill the wl-copy process and restore the clipboard.
            time.sleep(0.15)

        # 6. Restore previous clipboard content (if there was any)
        if previous_clipboard is not None:
            try:
                self._restore_clipboard(previous_clipboard)
                logger.debug("Previous clipboard content restored")
            except Exception as e:
                logger.debug(f"Could not restore clipboard content: {e}")
        else:
            # Clipboard was empty before — clear it
            try:
                self._clear_clipboard()
                logger.debug("Clipboard cleared (was empty before injection)")
            except Exception as e:
                logger.debug(f"Could not clear clipboard: {e}")

        return paste_result

    def _kill_background_wl_copy(self) -> None:
        """Terminate the background wl-copy process started by _restore_clipboard, if any."""
        proc = getattr(self, "_background_wl_copy", None)
        if proc is not None:
            if proc.poll() is None:  # still running
                try:
                    proc.terminate()
                    proc.wait(timeout=1)
                    logger.debug("Terminated previous background wl-copy process")
                except Exception as e:
                    logger.debug(f"Could not terminate background wl-copy: {e}")
                    try:
                        proc.kill()
                    except Exception:
                        pass
            self._background_wl_copy = None

    def _restore_clipboard(self, text: str) -> None:
        """
        Restore clipboard to a previous value using a persistent background process.

        Unlike _copy_to_clipboard (which is also a background wl-copy),
        this is explicitly for restoring the previous clipboard value.

        The process reference is stored in self._background_wl_copy so that the next
        call to _copy_to_clipboard can terminate it before registering a new clipboard
        offer (two concurrent wl-copy processes would race for the clipboard).

        Args:
            text: The text to place back into the clipboard
        """
        if shutil.which("wl-copy"):
            try:
                proc = subprocess.Popen(
                    ["wl-copy", text],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._background_wl_copy = proc
                logger.debug("Clipboard restored via wl-copy (background)")
                return
            except Exception as e:
                logger.debug(f"wl-copy restore failed: {e}")

        if shutil.which("xclip"):
            try:
                subprocess.Popen(
                    ["xclip", "-selection", "clipboard"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                ).communicate(input=text.encode())
                logger.debug("Clipboard restored via xclip")
                return
            except Exception as e:
                logger.debug(f"xclip restore failed: {e}")

        if shutil.which("xsel"):
            try:
                subprocess.Popen(
                    ["xsel", "--clipboard", "--input"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                ).communicate(input=text.encode())
                logger.debug("Clipboard restored via xsel")
                return
            except Exception as e:
                logger.debug(f"xsel restore failed: {e}")

    def _clear_clipboard(self) -> None:
        """Clear the clipboard contents."""
        if shutil.which("wl-copy"):
            try:
                subprocess.Popen(
                    ["wl-copy", "--clear"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                logger.debug("Clipboard cleared via wl-copy --clear")
                return
            except Exception as e:
                logger.debug(f"wl-copy --clear failed: {e}")

        # Fallback: write empty string
        self._restore_clipboard("")

    def _should_copy_to_clipboard(self) -> bool:
        """Check if copy-to-clipboard setting is enabled."""
        try:
            import json

            config_path = os.path.expanduser("~/.config/vocalinux/config.json")
            if os.path.exists(config_path):
                with open(config_path, "r") as f:
                    config = json.load(f)
                return config.get("text_injection", {}).get("copy_to_clipboard", True)
        except Exception as e:
            logger.debug(f"Could not read copy_to_clipboard setting: {e}")
        return True  # Default to enabled

    def _show_clipboard_fallback_notification(self):
        """Show a desktop notification when text is copied to clipboard as fallback."""
        try:
            subprocess.Popen(
                [
                    "notify-send",
                    "-i",
                    "edit-paste",
                    "-a",
                    "Vocalinux",
                    "Text copied to clipboard",
                    "Text injection failed - paste with Ctrl+V",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as e:
            logger.debug(f"Could not show clipboard notification: {e}")

    def inject_text(self, text: str) -> bool:
        """
        Inject text into the currently focused application.

        Args:
            text: The text to inject

        Returns:
            True if injection was successful, False otherwise
        """
        if not text or not text.strip():
            logger.debug("Empty text provided, skipping injection")
            return True

        logger.info(f"Starting text injection: '{text}' (length: {len(text)})")
        logger.debug(f"Environment: {self.environment}")

        # Get information about the current window/application
        self._log_current_window_info()

        # Note: No shell escaping needed - subprocess is called with list arguments,
        # which passes text directly without shell interpretation
        logger.debug(f"Text to inject: '{text}'")

        try:
            result = self._inject_with_clipboard(text)
            if result:
                logger.info("Text injection completed successfully")
            else:
                logger.error("Clipboard-based text injection failed")
                try:
                    from ..ui.audio_feedback import play_error_sound

                    play_error_sound()
                except ImportError:
                    logger.warning("Could not import audio feedback module")
            return result
        except Exception as e:
            logger.error(f"Failed to inject text: {e}", exc_info=True)
            try:
                from ..ui.audio_feedback import play_error_sound

                play_error_sound()
            except ImportError:
                logger.warning("Could not import audio feedback module")
            return False

    def _inject_with_xdotool(self, text: str):
        """
        Inject text using xdotool for X11 environments.

        Args:
            text: The text to inject
        """
        # Create environment with explicit X11 settings for Wayland compatibility
        env = os.environ.copy()

        if self.environment == DesktopEnvironment.WAYLAND_XDOTOOL:
            # Force X11 backend for XWayland
            env["GDK_BACKEND"] = "x11"
            env["QT_QPA_PLATFORM"] = "xcb"
            # Ensure DISPLAY is set correctly for XWayland
            if "DISPLAY" not in env or not env["DISPLAY"]:
                env["DISPLAY"] = ":0"

            logger.debug(f"Using XWayland with DISPLAY={env['DISPLAY']}")

            # Add a small delay to ensure text is injected properly
            time.sleep(0.3)  # Increased delay for better reliability

            # Try to ensure the window has focus using more robust approach
            try:
                # Get current active window
                active_window = subprocess.run(
                    ["xdotool", "getactivewindow"],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    check=False,
                )

                if active_window.returncode == 0 and active_window.stdout.strip():
                    window_id = active_window.stdout.strip()
                    # Focus explicitly on that window
                    subprocess.run(
                        ["xdotool", "windowactivate", "--sync", window_id],
                        env=env,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=False,
                    )
                    # Wait a moment for the focus to take effect
                    time.sleep(0.2)
            except Exception as e:
                logger.debug(f"Window focus command failed: {e}")

        # Inject text using xdotool
        try:
            max_retries = 2
            logger.debug(f"Starting xdotool injection with {max_retries} max retries")

            for retry in range(max_retries + 1):
                try:
                    # Inject in smaller chunks to avoid issues with very long text
                    chunk_size = 20  # Reduced chunk size for better reliability
                    total_chunks = (len(text) + chunk_size - 1) // chunk_size
                    logger.debug(
                        f"Splitting text into {total_chunks} chunks of max {chunk_size} chars"
                    )

                    for i in range(0, len(text), chunk_size):
                        chunk = text[i : i + chunk_size]
                        chunk_num = (i // chunk_size) + 1

                        # First try with clearmodifiers
                        cmd = ["xdotool", "type", "--clearmodifiers", chunk]
                        logger.debug(
                            f"Injecting chunk {chunk_num}/{total_chunks}: '{chunk}'"
                        )

                        subprocess.run(
                            cmd,
                            env=env,
                            check=True,
                            stderr=subprocess.PIPE,
                            text=True,
                            timeout=5,
                        )

                        # Add a larger delay between chunks
                        if i + chunk_size < len(text):
                            time.sleep(0.1)

                    logger.info(
                        f"Text injected using xdotool: '{text[:20]}...' ({len(text)} chars)"
                    )
                    break  # Successfully injected
                except subprocess.CalledProcessError as chunk_error:
                    if retry < max_retries:
                        logger.warning(
                            f"Retrying text injection (attempt {retry + 1}/{max_retries}): "
                            f"{chunk_error.stderr}"
                        )
                        time.sleep(0.5)  # Wait before retry
                    else:
                        logger.error(f"Final attempt failed: {chunk_error.stderr}")
                        raise  # Re-raise on final attempt
                except subprocess.TimeoutExpired:
                    if retry < max_retries:
                        logger.warning(
                            f"Text injection timeout, retrying (attempt {retry + 1}/{max_retries})"
                        )
                        time.sleep(0.5)
                    else:
                        logger.error("Text injection timed out on final attempt")
                        raise

            # Try to reset any stuck modifiers
            try:
                subprocess.run(
                    ["xdotool", "key", "--clearmodifiers", "Escape"],
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            except Exception:
                pass  # Ignore any errors from this command
        except subprocess.CalledProcessError as e:
            logger.error(f"xdotool error: {e.stderr}")
            raise

    def _inject_with_wayland_tool(self, text: str):
        """
        Inject text using a Wayland-compatible tool (wtype or ydotool).

        Args:
            text: The text to inject

        Raises:
            subprocess.CalledProcessError: If the tool fails, with stderr captured
        """
        if self.wayland_tool == "wtype":
            cmd = ["wtype", text]
        else:  # ydotool
            cmd = ["ydotool", "type", text]

        try:
            subprocess.run(cmd, check=True, stderr=subprocess.PIPE, text=True)
        except subprocess.CalledProcessError as e:
            # Re-raise with stderr preserved for better diagnostics
            raise subprocess.CalledProcessError(
                e.returncode, e.cmd, output=e.output, stderr=e.stderr
            ) from e

        logger.info(
            f"Text injected using {self.wayland_tool}: '{text[:20]}...' ({len(text)} chars)"
        )

    def _inject_keyboard_shortcut(self, shortcut: str) -> bool:
        """
        Inject a keyboard shortcut.

        Args:
            shortcut: The keyboard shortcut to inject (e.g., "ctrl+z", "ctrl+a")

        Returns:
            True if injection was successful, False otherwise
        """
        logger.debug(f"Injecting keyboard shortcut: {shortcut}")

        try:
            if (
                self.environment == DesktopEnvironment.X11
                or self.environment == DesktopEnvironment.WAYLAND_XDOTOOL
                or self.environment == DesktopEnvironment.X11_IBUS
            ):
                return self._inject_shortcut_with_xdotool(shortcut)
            elif self.environment == DesktopEnvironment.WAYLAND_IBUS:
                # IBus doesn't handle shortcuts — use xdotool if available, else wayland tool
                if shutil.which("xdotool"):
                    return self._inject_shortcut_with_xdotool(shortcut)
                else:
                    return self._inject_shortcut_with_wayland_tool(shortcut)
            else:
                return self._inject_shortcut_with_wayland_tool(shortcut)
        except Exception as e:
            logger.error(f"Failed to inject keyboard shortcut '{shortcut}': {e}")
            return False

    def _inject_shortcut_with_xdotool(self, shortcut: str) -> bool:
        """
        Inject a keyboard shortcut using xdotool.

        Args:
            shortcut: The keyboard shortcut to inject

        Returns:
            True if successful, False otherwise
        """
        # Create environment with explicit X11 settings for Wayland compatibility
        env = os.environ.copy()

        if self.environment == DesktopEnvironment.WAYLAND_XDOTOOL:
            env["GDK_BACKEND"] = "x11"
            env["QT_QPA_PLATFORM"] = "xcb"
            if "DISPLAY" not in env or not env["DISPLAY"]:
                env["DISPLAY"] = ":0"

        try:
            cmd = ["xdotool", "key", "--clearmodifiers", shortcut]
            subprocess.run(cmd, env=env, check=True, stderr=subprocess.PIPE, text=True)
            logger.debug(f"Keyboard shortcut '{shortcut}' injected successfully")
            return True
        except subprocess.CalledProcessError as e:
            logger.error(f"xdotool shortcut error: {e.stderr}")
            return False

    def _inject_shortcut_with_wayland_tool(self, shortcut: str) -> bool:
        """
        Inject a keyboard shortcut using a Wayland-compatible tool.

        Args:
            shortcut: The keyboard shortcut to inject

        Returns:
            True if successful, False otherwise
        """
        if self.wayland_tool == "wtype":
            # wtype supports key combinations via -M (modifier) and -k (key) flags
            # e.g. "ctrl+v" → wtype -M ctrl -k v
            try:
                parts = shortcut.lower().split("+")
                key = parts[-1]
                modifiers = parts[:-1]
                cmd = ["wtype"]
                for mod in modifiers:
                    cmd += ["-M", mod]
                cmd += ["-k", key]
                for mod in reversed(modifiers):
                    cmd += ["-m", mod]
                subprocess.run(cmd, check=True, stderr=subprocess.PIPE, text=True)
                logger.debug(
                    f"Keyboard shortcut '{shortcut}' injected successfully via wtype"
                )
                return True
            except subprocess.CalledProcessError as e:
                logger.error(f"wtype shortcut error: {e.stderr}")
                return False
        elif self.wayland_tool == "ydotool":
            try:
                # ydotool uses raw Linux input keycodes, not key names.
                # Convert a human-readable shortcut like "ctrl+v" into the
                # keycode sequence expected by ydotool:
                #   press all keys in order  (keycode:1)
                #   release all keys in reverse order (keycode:0)
                KEY_MAP = {
                    "ctrl": 29,
                    "control": 29,
                    "shift": 42,
                    "alt": 56,
                    "super": 125,
                    "win": 125,
                    "logo": 125,
                    "a": 30,
                    "b": 48,
                    "c": 46,
                    "d": 32,
                    "e": 18,
                    "f": 33,
                    "g": 34,
                    "h": 35,
                    "i": 23,
                    "j": 36,
                    "k": 37,
                    "l": 38,
                    "m": 50,
                    "n": 49,
                    "o": 24,
                    "p": 25,
                    "q": 16,
                    "r": 19,
                    "s": 31,
                    "t": 20,
                    "u": 22,
                    "v": 47,
                    "w": 17,
                    "x": 45,
                    "y": 21,
                    "z": 44,
                    "1": 2,
                    "2": 3,
                    "3": 4,
                    "4": 5,
                    "5": 6,
                    "6": 7,
                    "7": 8,
                    "8": 9,
                    "9": 10,
                    "0": 11,
                    "return": 28,
                    "enter": 28,
                    "escape": 1,
                    "esc": 1,
                    "backspace": 14,
                    "tab": 15,
                    "space": 57,
                    "delete": 111,
                    "home": 102,
                    "end": 107,
                    "pageup": 104,
                    "pagedown": 109,
                    "up": 103,
                    "down": 108,
                    "left": 105,
                    "right": 106,
                    "f1": 59,
                    "f2": 60,
                    "f3": 61,
                    "f4": 62,
                    "f5": 63,
                    "f6": 64,
                    "f7": 65,
                    "f8": 66,
                    "f9": 67,
                    "f10": 68,
                    "f11": 87,
                    "f12": 88,
                }
                parts = shortcut.lower().split("+")
                codes = []
                for part in parts:
                    part = part.strip()
                    if part in KEY_MAP:
                        codes.append(KEY_MAP[part])
                    else:
                        logger.warning(
                            f"ydotool: unknown key name '{part}' in shortcut '{shortcut}'"
                        )
                        return False

                # Build the argument list: press all, then release all in reverse
                key_args = [f"{c}:1" for c in codes] + [
                    f"{c}:0" for c in reversed(codes)
                ]
                cmd = ["ydotool", "key"] + key_args
                logger.debug(f"ydotool key command: {cmd}")
                subprocess.run(cmd, check=True, stderr=subprocess.PIPE, text=True)
                logger.debug(f"Keyboard shortcut '{shortcut}' injected successfully")
                return True
            except subprocess.CalledProcessError as e:
                logger.error(f"ydotool shortcut error: {e.stderr}")
                return False
        else:
            logger.warning(f"Keyboard shortcuts not supported with {self.wayland_tool}")
            return False

    def _log_current_window_info(self):
        """Log information about the current window/application for debugging."""
        try:
            if (
                self.environment == DesktopEnvironment.X11
                or self.environment == DesktopEnvironment.WAYLAND_XDOTOOL
            ):
                self._log_x11_window_info()
            else:
                logger.debug("Window info logging not available for pure Wayland")
        except Exception as e:
            logger.debug(f"Could not get window info: {e}")

    def _log_x11_window_info(self):
        """Log X11 window information."""
        env = os.environ.copy()

        if self.environment == DesktopEnvironment.WAYLAND_XDOTOOL:
            env["GDK_BACKEND"] = "x11"
            env["QT_QPA_PLATFORM"] = "xcb"
            if "DISPLAY" not in env or not env["DISPLAY"]:
                env["DISPLAY"] = ":0"

        try:
            # Get active window ID
            result = subprocess.run(
                ["xdotool", "getactivewindow"],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
                timeout=2,
            )
            window_id = result.stdout.strip()
            logger.debug(f"Active window ID: {window_id}")

            # Get window name
            result = subprocess.run(
                ["xdotool", "getwindowname", window_id],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
                timeout=2,
            )
            window_name = result.stdout.strip()
            logger.info(f"Target window: '{window_name}' (ID: {window_id})")

            # Get window class
            result = subprocess.run(
                ["xdotool", "getwindowclassname", window_id],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
                timeout=2,
            )
            window_class = result.stdout.strip()
            logger.debug(f"Window class: {window_class}")

            # Get window PID
            result = subprocess.run(
                ["xdotool", "getwindowpid", window_id],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
                timeout=2,
            )
            window_pid = result.stdout.strip()
            logger.debug(f"Window PID: {window_pid}")

            # Try to get process name
            try:
                with open(f"/proc/{window_pid}/comm", "r") as f:
                    process_name = f.read().strip()
                logger.info(f"Target process: {process_name} (PID: {window_pid})")
            except Exception:
                pass

        except subprocess.TimeoutExpired:
            logger.warning("Timeout getting window information")
        except subprocess.CalledProcessError as e:
            logger.debug(f"xdotool command failed: {e.stderr}")
        except Exception as e:
            logger.debug(f"Error getting window info: {e}")
