import subprocess
import os
import signal
import json
import appdirs
import sys
import hashlib
import tempfile
from pathlib import Path
from lmrunner.model_store import ModelStore, load_catalog


class LMRunner:
    def __init__(self, termux_paths=False):
        self.termux = termux_paths

        CONFIG_DIR = Path(appdirs.user_config_dir(appname='lmrunner'))
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)

        self.model_store            = ModelStore(CONFIG_DIR)
        self.llm_config_path        = self.model_store.config_path
        self.llm_server_config_path = CONFIG_DIR / 'llm_server_config.json'
        self.proc_list              = CONFIG_DIR / 'process_list.json'

        self.target_server_app      = ""
        self.use_python_server_lib  = False
        self.autostart_endpoint     = ""

        if self.termux:
            self.model_base_dir     = Path(os.path.expanduser("~/storage/shared/lmrunner/Models"))
        else:
            self.model_base_dir     = Path(os.path.expanduser("~/lmrunner/Models"))

        self.model_base_dir.mkdir(parents=True, exist_ok=True)
        os.environ["LLAMA_CACHE"] = str(self.model_base_dir)

        self.llm_config             = self.model_store.list_models()
        self.llm_server_config      = None
        self.load_config()

        self.processes              = {}
        self.llm_process_running    = False

        # Start endpoint if autostart is enabled
        if self.autostart_endpoint != "":
            self.create_endpoint(self.autostart_endpoint)

        self.update_process_list_file()

    def load_config(self):
        self.llm_config = self.model_store.list_models()

        """
        Load and parse the llm_server_config.json file into structured variables.
        """
        try:
            if not self.llm_server_config_path.exists():
                # Create llm config file if not existing
                # Template content of the llm_server_config.json
                tmp_llm_server_config = {
                    "llama-server-path": "~/lmrunner/Llamacpp/llama.cpp/build/bin/llama-server",
                    "use-llama-server-python": "False",
                    "autostart-endpoint": ""
                    }

                with self.llm_server_config_path.open('w') as f:
                    json.dump(tmp_llm_server_config, f, indent=4)

            with open(self.llm_server_config_path, "r") as f:
                self.llm_server_config      = json.load(f)
                self.target_server_app      = Path(os.path.expanduser(self.llm_server_config["llama-server-path"]))
                self.use_python_server_lib  = json.loads(str(self.llm_server_config["use-llama-server-python"]).lower())
                self.autostart_endpoint     = self.llm_server_config["autostart-endpoint"]

        except Exception as e:
            print(f"Failed to load config file {self.llm_server_config_path}: {e}")
            self.llm_server_config = None

    def show_llm_config(self, config_set):
        found = False
        for conf in self.llm_config:
            if conf.get("name") == config_set:
                print(f"Parameters for LLM config set '{config_set}':")
                for k, v in conf.items():
                    print(f"  {k}: {v}")
                found = True
                break
        if not found:
            print(f"No LLM config set found with name '{config_set}'.")

    def show_llm_server_config(self):
        print("Parameters in llm_server_config.json:")
        for k, v in self.llm_server_config.items():
            print(f"  {k}: {v}")
    
    def get_llm_server_config_path(self):
        return self.llm_server_config_path
    
    def get_llm_server_config(self):
        return self.llm_server_config

    def get_llm_config_path(self):
        return self.llm_config_path
    
    def get_llm_config(self):
        return self.llm_config

    def refresh_config(self):
        self.llm_server_config = None
        self.load_config()

    def get_model_catalog(self):
        return load_catalog()

    def import_models(self, models):
        count = self.model_store.import_models(models)
        self.llm_config = self.model_store.list_models()
        return count

    def listendpoints(self):
        print("Available LLM endpoint configs:")

        for config in self.llm_config:
            name = config.get("name", "Unnamed LLM")
            print(f"  {name}")

    def get_endpoints(self):
        return self.model_store.list_models()

    def edit_llm_conf(self, config_set, key, value):
        if key == "name":
            raise ValueError("Use rename_llm_config to change a model name.")
        model = self.model_store.get(config_set)
        if model is None or key not in model:
            raise ValueError("Unknown model or parameter.")
        model[key] = value
        self.model_store.save(model)
        self.llm_config = self.model_store.list_models()

    def edit_llm_server_conf(self, key, value):
        if key not in self.llm_server_config:
            print(f"Key '{key}' not found in llm_server_config.json. Adding it.")
        self.llm_server_config[key] = value
        try:
            with open(self.llm_server_config_path, "w") as f:
                json.dump(self.llm_server_config, f, indent=4)
            self.refresh_config()
            print(f"Updated '{key}' in llm_server_config.json to '{value}'.")
        except Exception as e:
            print(f"Failed to update llm_server_config.json: {e}")

    def save_server_config(self, settings: dict) -> None:
        keys = ("llama-server-path", "use-llama-server-python", "autostart-endpoint")
        if not isinstance(settings, dict) or set(settings) != set(keys):
            raise ValueError("Invalid server settings.")
        path, backend, autostart = (settings[key] for key in keys)
        if not isinstance(path, str) or not path.strip() or backend not in ("True", "False"):
            raise ValueError("Invalid server settings.")
        if not isinstance(autostart, str) or (autostart and self.model_store.get(autostart) is None):
            raise ValueError("Unknown autostart model.")
        updated = {**self.llm_server_config, **settings}
        fd, temporary = tempfile.mkstemp(prefix=".server-config-", dir=self.llm_server_config_path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(updated, file, indent=4)
                file.write("\n")
            os.replace(temporary, self.llm_server_config_path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        self.refresh_config()

    def set_autostart_endpoint(self, name)->bool:
        try:
            key = "autostart-endpoint"
            self.llm_server_config[key] = name

            with open(self.llm_server_config_path, "w") as f:
                json.dump(self.llm_server_config, f, indent=4)
            self.refresh_config()
            self.autostart_endpoint = name

            print(f"--> Updated '{key}' in llm_server_config.json to '{name}'.")

            return True

        except Exception as e:
            print(f"--> Failed to update llm_server_config.json: {e}")
            return False

    def create_new_llm_config(self, new_name):
        if self.model_store.get(new_name) is not None:
            raise ValueError(f"Model '{new_name}' already exists.")
        template = {
                "name": new_name,
                "ip": "",
                "port": "4000",
                "model": "llm_model.gguf",
                "hf-repo": "",
                "hf-file": "",
                "ctx-size": "",
                "flash-attn": "",
                "no-kv-offload": "",
                "no-mmap": "",
                "cache-type-k": "",
                "cache-type-v": "",
                "n-gpu-layers": "",
                "reasoning": "",
                "lora": "",
                "no-context-shift": "",
                "api-key": ""
            }
        self.model_store.save(template)
        self.llm_config = self.model_store.list_models()
        return True

    def delete_llm_config(self, del_name):
        deleted = self.model_store.delete(del_name)
        self.llm_config = self.model_store.list_models()
        return deleted
    
    def rename_llm_config(self, old_name, new_name):
        renamed = self.model_store.rename(old_name, new_name)
        self.llm_config = self.model_store.list_models()
        return renamed
    
    def create_endpoint(self, name)->list[bool, str]:
        """
        Start a new process running ./llama_server with parameters from the config for the given LLM name.
        """
        llm_config = self.model_store.get(name)

        if llm_config is None:
            print(f"--> No configuration found for LLM with name '{name}'.")
            return [False, f"No configuration found for LLM with name '{name}'."]

        # Build command line arguments from the config
        args = []
        self.args_dict = {}
        for key, value in llm_config.items():
            if key == "name":
                continue  # skip name in args

            if value == "" or str(value).lower() == "default":
                continue # skip default values

            # Convert key to command line argument format, e.g. "model-path" -> "--model-path"
            arg_key = f"--{key}"

            # Convert boolean to flag or no flag
            if str(value).lower() in ("true", "false"):
                if str(value).lower() == "true":
                    args.append(arg_key)
                    self.args_dict[arg_key] = True
                # if false, skip adding the flag
            else:
                if arg_key == "--model":
                    # Check if model is at absolute path or model base dir available
                    model_path = str(value)

                    # Checking model path absolute + relative to model base dir
                    if not os.path.isfile(model_path):
                        model_path = os.path.join(self.model_base_dir, str(value))

                        if not os.path.isfile(model_path):
                            # Model is not available -> return error
                            print("--> Error: Model file not found.")
                            return [False, "Error: Model file not found."]

                    value = model_path

                if (arg_key == "--hf-repo" or arg_key == "--hf-file") and self.use_python_server_lib:
                    # Ignore unsupported parameters because of outdated python bindings
                    continue

                args.append(arg_key)
                args.append(str(value))
                self.args_dict[arg_key] = value

        # Start the process using create_process
        if not self.create_process(name, self.target_server_app, *args):
            return [False, f"Could not start endpoint '{name}': server executable not found or process already running."]
        return [True, f"Endpoint '{name}' started successfully."]

    def create_process(self, name, executable_path, *args):
        if name in self.processes:
            if self.processes[name].poll() is None:
                print(f"--> Process with name '{name}' already exists.")
                return False
            del self.processes[name]
            self.update_process_list_file()
        
        kwargs = {}

        if os.name == "posix":
            kwargs["preexec_fn"] = os.setsid
        elif os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP

        # Keep child output off the terminal, otherwise it overwrites the full-screen UI.
        if self.use_python_server_lib:
            command = [sys.executable, "-m", "llama_cpp.server", *args]
        else:
            if not os.path.exists(self.target_server_app ):
                print("--> Error: llama-server executable file not found.")
                return False
            command = [executable_path, *args]

        # shortcut: append-only logs grow indefinitely; rotate if server logging becomes large.
        log_fd = os.open(self.endpoint_log_path(name),
                         os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600)
        if os.name == "posix":
            os.fchmod(log_fd, 0o600)
        with os.fdopen(log_fd, "ab") as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, **kwargs)

        self.processes[name] = process

        print(f"--> Process '{name}' started with PID {process.pid}.")
        self.update_process_list_file()
        return True

    def endpoint_log_path(self, name: str) -> Path:
        return self.proc_list.parent / f"endpoint-{hashlib.sha256(name.encode('utf-8')).hexdigest()}.log"

    def stop_process(self, name)->list[bool, str]:
        if name not in self.processes:
            print(f"--> No process found with name '{name}'.")
            return [False, f"No process found with name '{name}'."]

        process = self.processes[name]
        if process.poll() is None:
            try:
                # Kill the entire process group
                if os.name == "posix":
                    os.killpg(os.getpgid(process.pid), signal.SIGTERM)
                elif os.name == "nt":
                    process.send_signal(signal.CTRL_BREAK_EVENT)

                process.wait(timeout=5)

                del self.processes[name]
                self.update_process_list_file()
                print(f"--> Process '{name}' with PID {process.pid} has been stopped.")
                return [True, f"Process '{name}' with PID {process.pid} has been stopped."]

            except subprocess.TimeoutExpired:
                try:
                    if os.name == "posix":
                        os.killpg(os.getpgid(process.pid), signal.SIGKILL)
                    else:
                        process.kill()
                    process.wait()
                    del self.processes[name]
                    self.update_process_list_file()
                    return [True, f"Process '{name}' force-stopped after timeout."]
                except Exception as e:
                    return [False, f"Failed to force-stop process '{name}': {e}"]
            except Exception as e:
                return [False, f"Failed to stop process '{name}': {e}"]

        else:
            del self.processes[name]
            self.update_process_list_file()
            print(f"--> Process '{name}' is not running.")
            return [False, f"Process '{name}' is not running."]

    def restart_process(self, name)->list[bool, str]:
        output_list = []
        _, stopped = self.stop_process(name)
        output_list.append(stopped)
        start_ok, output = self.create_endpoint(name)
        output_list.append(output)
        self.update_process_list_file()
        return [start_ok, "\n".join(output_list)]

    def stop_all_processes(self)->list:
        output_list = []
        names = list(self.processes.keys())
        for name in names:
            _, output_proc = self.stop_process(name)
            output_list.append(output_proc)
        self.update_process_list_file()
        return output_list
    
    def list_processes(self)->list:
        self.update_process_list_file()

        processes = []
        if len(self.processes.items()) > 0:
            for name, process in self.processes.items():
                status = "running" if process.poll() is None else "stopped"
                processes.append(f"Process '{name}': PID {process.pid}, Status: {status}")
            for proc in processes:
                print(proc)
            return processes

        else:
            processes.append("No processes currently running.")
            print(processes[0])
            return processes

    def update_process_list_file(self):
        process_list = {
            name: {
                "pid": process.pid,
                "status": "running" if process.poll() is None else "stopped"
            }
            for name, process in self.processes.items()
        }
        with open(self.proc_list, "w") as file:
            json.dump(process_list, file, indent=4)

        # Update running param
        for name, process in self.processes.items():
            if process.poll() != None:
                # Process is running
                self.process_started = True

    def process_started(self):
        if len(self.processes.items()) > 0:
            for name, process in self.processes.items():
                if process.poll() != None:
                    # Process is running
                    self.process_started = True
                    return True
        else:
            return False

        
            
