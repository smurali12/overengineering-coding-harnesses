"""Fixed file RPC executed inside the task container, never on the controller."""
import json
import os
import shutil
import stat
import sys


def kind(mode):
    return ("file" if stat.S_ISREG(mode) else "directory" if stat.S_ISDIR(mode)
            else "symlink" if stat.S_ISLNK(mode) else "other")


def info(st):
    return dict(type=kind(st.st_mode), size=st.st_size, mtimeMs=st.st_mtime_ns / 1e6)


def dispatch(op, path, args):
    if op == "stat":
        return info(os.lstat(path))
    if op == "list":
        if not os.path.isdir(path):
            raise TypeError(kind(os.stat(path).st_mode))
        with os.scandir(path) as entries:
            return [dict(name=e.name, type=kind(e.stat(follow_symlinks=False).st_mode)) for e in entries]
    if op == "read":
        st = os.stat(path)
        if not stat.S_ISREG(st.st_mode):
            raise TypeError(kind(st.st_mode))
        with open(path, "rb") as stream:
            if args:
                stream.seek(int(args[0]))
            print(json.dumps(info(st)), flush=True)
            if args:
                remaining = int(args[1])
                while remaining:
                    chunk = stream.read(min(remaining, 65536))
                    if not chunk:
                        break
                    sys.stdout.buffer.write(chunk)
                    remaining -= len(chunk)
            else:
                shutil.copyfileobj(stream, sys.stdout.buffer)
        return None
    if op in ("write", "append"):
        if op == "write":
            os.makedirs(os.path.dirname(path), exist_ok=True)
        # Match the local driver's ordinary write: follow symlinks and preserve
        # the inode and mode of an existing file.
        with open(path, "ab" if op == "append" else "wb") as stream:
            shutil.copyfileobj(sys.stdin.buffer, stream)
    elif op == "remove":
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
    elif op == "mkdir":
        os.makedirs(path, exist_ok=True)
    elif op == "move":
        dest = args[0]
        if os.path.isdir(dest) and not os.path.islink(dest):
            dest = os.path.join(dest, os.path.basename(path))
        os.rename(path, dest)
    else:
        raise ValueError("Unsupported file operation")


if __name__ == "__main__":
    try:
        op, path, *args = sys.argv[1:]
        result = dispatch(op, path, args)
        if result is not None:
            print(json.dumps(result))
    except (FileNotFoundError, NotADirectoryError) as error:
        sys.exit(44)
    except TypeError as error:
        print(str(error), file=sys.stderr)
        sys.exit(45)

    except OSError as error:
        import errno
        if error.errno not in (errno.EACCES,errno.EPERM,errno.EROFS,errno.ELOOP,errno.EISDIR,errno.EEXIST,errno.ENAMETOOLONG,errno.ENOTEMPTY):
            raise
        print(error.strerror, file=sys.stderr)
        sys.exit(46)
