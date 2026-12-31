from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(app, "secret_key", "test")
    client = app.test_client()
    with client.session_transaction() as session:
        session["logged_in"] = True
    return client


@pytest.fixture
def upload(client, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)

    def send(filename="episode.mp3"):
        return client.put(
            "/assets/folder/upload",
            data={"folder": "news", "file": (BytesIO(b"new audio"), filename)},
        )

    with patch("app.assets.ssh.Connection") as connection:
        yield send, connection.return_value.sftp.return_value


@pytest.mark.parametrize("existing", ["episode.mp3", "Episode.mp3"])
def test_existing_file_is_not_uploaded(upload, existing):
    send, sftp = upload
    sftp.listdir.return_value = [existing]

    response = send()

    assert response.status_code == 409
    assert "episode.mp3 already exists" in response.json["response"]
    sftp.listdir.assert_called_once_with("shows/news")
    sftp.putfo.assert_not_called()


def test_folder_links_and_delete_buttons_use_the_exact_filenames(client):
    with patch("app.assets.ssh.Connection") as connection:
        connection.return_value.run.side_effect = [
            SimpleNamespace(stdout="news\n"),
            SimpleNamespace(stdout="Episode.mp3\nepisode.mp3\n"),
        ]
        response = client.get("/assets/folder/news")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    for name in ("Episode.mp3", "episode.mp3"):
        assert f'/shows/news/{name}"' in html
        assert f"deleteFile('{name}')" in html


def test_new_file_is_uploaded(upload):
    send, sftp = upload
    sftp.listdir.return_value = ["older.mp3"]
    transferred = []
    sftp.putfo.side_effect = lambda stream, path: transferred.append(stream.read())

    response = send()

    assert response.status_code == 200
    assert response.json["response"] == "episode.mp3 has been uploaded to news"
    assert transferred == [b"new audio"]
    temporary = sftp.putfo.call_args.args[1]
    assert temporary != "shows/news/episode.mp3"
    sftp.rename.assert_called_once_with(temporary, "shows/news/episode.mp3")


def test_file_created_during_upload_is_not_replaced(upload):
    send, sftp = upload
    sftp.listdir.side_effect = [[], ["episode.mp3"]]
    sftp.rename.side_effect = OSError("Failure")

    response = send()

    assert response.status_code == 409
    sftp.remove.assert_called_once_with(sftp.putfo.call_args.args[1])


def test_failed_upload_cleans_up_without_publishing(upload):
    send, sftp = upload
    sftp.listdir.return_value = []
    sftp.putfo.side_effect = OSError("Transfer failed")

    response = send()

    assert response.status_code == 500
    sftp.rename.assert_not_called()
    sftp.remove.assert_called_once_with(sftp.putfo.call_args.args[1])


def test_invalid_filename_is_rejected_before_transfer(upload):
    send, sftp = upload

    assert send("subfolder/episode.mp3").status_code == 400
    sftp.putfo.assert_not_called()
