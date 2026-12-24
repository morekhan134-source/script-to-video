import os
import re
import tempfile
import requests
import streamlit as st
import edge_tts

from moviepy import (
    VideoFileClip,
    AudioFileClip,
    concatenate_videoclips,
    vfx,
)

st.set_page_config(page_title="Script to Video", page_icon="🎬", layout="wide")

SIZES = {
    "YouTube Long (16:9)": (1280, 720),
    "YouTube Shorts / Reels (9:16)": (720, 1280),
    "Square (1:1)": (720, 720),
}

VOICES = {
    "Hindi male": "hi-IN-MadhurNeural",
    "English (US) male": "en-US-GuyNeural",
    "English (UK) male": "en-GB-RyanNeural",
}

STOP = set("""a an the and or but if of to in on at for with from by as is are was were be been being
this that these those it its i me my we our you your he she they them their his her so then than too
very can could should would will just not no yes do does did have has had
ye yeh woh wo hai hain tha thi the ho hota hoti ka ki ke ko se me mein par pe aur ya bhi
to toh nahi kya kyun kyu jab tab jo koi kuch bahut hum tum aap main mera meri tera teri
raha rahi rahe karna karo kar kiya gaya gayi liye lie""".split())


def get_pexels_key():
    try:
        key = st.secrets.get("PEXELS_KEY", "")
    except Exception:
        key = ""
    return key or os.environ.get("PEXELS_KEY", "")


def split_scenes(script):
    lines = [line.strip() for line in script.splitlines() if line.strip()]
    scenes = []
    for line in lines:
        scenes.extend(
            part.strip()
            for part in re.split(r"(?<=[.!?\u0964])\s+", line)
            if part.strip()
        )
    return scenes


def keywords(text, count=4):
    words = re.findall(r"[A-Za-z]{3,}", text.lower())
    words = [word for word in words if word not in STOP]
    words.sort(key=len, reverse=True)
    result = []
    for word in words:
        if word not in result:
            result.append(word)
    return " ".join(result[:count]) or "landscape nature"


def get_clip(query, index, portrait, api_key, work_dir):
    headers = {"Authorization": api_key}
    orientation = "portrait" if portrait else "landscape"
    queries = [query, query.split()[0] if query.split() else "nature", "nature"]
    videos = []

    for search_term in queries:
        response = requests.get(
            "https://api.pexels.com/videos/search",
            headers=headers,
            params={
                "query": search_term,
                "per_page": 5,
                "orientation": orientation,
            },
            timeout=30,
        )
        response.raise_for_status()
        videos = response.json().get("videos", [])
        if videos:
            break

    if not videos:
        raise RuntimeError(
            f'Pexels par "{query}" ke liye video nahi mila. Visual keywords badal kar try karo.'
        )

    video_files = videos[0].get("video_files", [])
    if not video_files:
        raise RuntimeError("Pexels result mein downloadable video file nahi mili.")

    suitable = [f for f in video_files if f.get("width", 0) >= 700]
    chosen = min(suitable, key=lambda f: f.get("width", 99999)) if suitable else max(
        video_files, key=lambda f: f.get("width", 0)
    )

    video_url = chosen.get("link")
    if not video_url:
        raise RuntimeError("Pexels ne video download link nahi diya.")

    response = requests.get(video_url, timeout=120)
    response.raise_for_status()
    path = os.path.join(work_dir, f"clip_{index}.mp4")

    with open(path, "wb") as file:
        file.write(response.content)

    return path


def make_voice(text, index, voice_name, work_dir):
    path = os.path.join(work_dir, f"voice_{index}.mp3")
    edge_tts.Communicate(text, voice_name).save_sync(path)
    return path


def fit_clip(clip, size):
    width, height = size
    target_ratio = width / height
    clip_ratio = clip.w / clip.h

    if clip_ratio < target_ratio:
        clip = clip.resized(width=width)
    else:
        clip = clip.resized(height=height)

    return clip.cropped(
        x_center=clip.w / 2,
        y_center=clip.h / 2,
        width=width,
        height=height,
    )


def render_video(scenes, size, voice_name, api_key, progress_bar):
    work_dir = tempfile.mkdtemp(prefix="script_video_")
    parts = []
    audio_files = []
    source_clips = []
    final_clip = None

    try:
        for index, scene in enumerate(scenes):
            audio_path = make_voice(
                scene["text"], index, voice_name, work_dir
            )
            audio = AudioFileClip(audio_path)
            audio_files.append(audio)

            video_path = get_clip(
                scene["kw"],
                index,
                size[1] > size[0],
                api_key,
                work_dir,
            )

            source = VideoFileClip(video_path).without_audio()
            source_clips.append(source)

            if source.duration < audio.duration:
                visual = source.with_effects([
                    vfx.Loop(duration=audio.duration)
                ])
            else:
                visual = source.subclipped(0, audio.duration)

            visual = fit_clip(visual, size)
            parts.append(visual.with_audio(audio))

            progress_bar.progress((index + 1) / len(scenes))

        final_clip = concatenate_videoclips(parts, method="compose")

        output_path = os.path.join(work_dir, "video.mp4")

        final_clip.write_videofile(
            output_path,
            fps=24,
            codec="libx264",
            audio_codec="aac",
            logger=None,
        )

        return output_path, work_dir

    except Exception:
        raise

    finally:
        if final_clip:
            try:
                final_clip.close()
            except Exception:
                pass

        for clip in source_clips:
            try:
                clip.close()
            except Exception:
                pass

        for audio in audio_files:
            try:
                audio.close()
            except Exception:
                pass


st.title("🎬 Script to Video Studio")
st.caption("Script paste karo, scenes check karo aur MP4 video banao.")

with st.sidebar:
    st.header("Video settings")
    video_format = st.selectbox("Video format", list(SIZES.keys()))
    voice_label = st.selectbox("Voice", list(VOICES.keys()))
    st.caption("Is version mein captions aur background music nahi hain.")

script = st.text_area(
    "Apna script yahan paste karo",
    height=220,
    placeholder="Har sentence ko alag line mein likho...",
)

if st.button("Scenes banao", type="secondary"):
    if not script.strip():
        st.warning("Pehle apna script paste karo.")
    else:
        scene_texts = split_scenes(script)

        if len(scene_texts) > 20:
            st.warning("Free server ke liye pehle 20 scenes tak test karo.")
            scene_texts = scene_texts[:20]

        st.session_state["scenes"] = [
            {"text": item, "kw": keywords(item)}
            for item in scene_texts
        ]

if st.session_state.get("scenes"):
    st.subheader("Scenes aur visual keywords check karo")
    st.caption(
        "Agar visual match nahi hota, keywords English mein badlo. "
        'Example: "abandoned town", "desert road", "stormy ocean".'
    )

    updated_scenes = []

    for index, scene in enumerate(st.session_state["scenes"]):
        col1, col2 = st.columns([5, 2])

        scene_text = col1.text_area(
            f"Scene {index + 1}",
            value=scene["text"],
            key=f"scene_text_{index}",
            height=90,
        )

        visual_keywords = col2.text_input(
            "Visual keywords",
            value=scene["kw"],
            key=f"scene_kw_{index}",
        )

        updated_scenes.append({
            "text": scene_text.strip(),
            "kw": visual_keywords.strip(),
        })

    st.session_state["scenes"] = updated_scenes

    if st.button("Video banao", type="primary"):
        api_key = get_pexels_key()

        if not api_key:
            st.error(
                "Pexels API key nahi mili. Streamlit Secrets mein PEXELS_KEY add karo."
            )

        elif not any(scene["text"] for scene in updated_scenes):
            st.error("Scenes mein text add karo.")

        elif any(not scene["kw"] for scene in updated_scenes):
            st.error("Har scene ke visual keywords bharna zaroori hai.")

        else:
            progress = st.progress(0)

            try:
                with st.spinner("Video ban raha hai. Thoda waqt lag sakta hai..."):
                    output, work_dir = render_video(
                        updated_scenes,
                        SIZES[video_format],
                        VOICES[voice_label],
                        api_key,
                        progress,
                    )

                st.success("Video ready hai!")
                st.video(output)

                with open(output, "rb") as video_file:
                    st.download_button(
                        "Download MP4",
                        data=video_file.read(),
                        file_name="script_video.mp4",
                        mime="video/mp4",
                    )

            except Exception as error:
                st.error(f"Video generate nahi hua: {error}")
                st.info(
                    "Pehle 2–4 scenes se test karo. Agar error aaye, uska screenshot bhejo."
                )nz_temp_audio.m4a")

        final_clip.write_videofile(
            output_path,
            fps=24,
            codec="libx264",
            audio_codec="aac",
            temp_audiofile=temp_audio,
            remove_temp=True,
            preset="veryfast",
            threads=2,
            logger=None,
        )

        if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError("MP4 file create nahi hui. Dobara try karo.")

        return output_path, work_dir

    finally:
        if final_clip:
            try:
                final_clip.close()
            except Exception:
                pass

        for clip in source_clips:
            try:
                clip.close()
            except Exception:
                pass

        for audio in audio_files:
            try:
                audio.close()
            except Exception:
                pass


st.title("🎬 ANZ Script to Video Studio")
st.caption(
    "Script paste karo, scenes aur visual keywords automatically banao, "
    "phir MP4 export karo."
)

with st.sidebar:
    st.header("Video settings")
    video_format = st.selectbox("Video format", list(SIZES.keys()))
    voice_label = st.selectbox("Voice", list(VOICES.keys()))
    st.caption("Male voice only. Captions aur background music nahi hain.")
    st.caption("Visuals Pexels stock footage se aayenge; AI-generated video nahi.")
    st.caption(
        "Long scripts supported hain, lekin free server par bahut lambi "
        "rendering timeout ho sakti hai."
    )

script = st.text_area(
    "Apna script yahan paste karo",
    height=240,
    placeholder="Har sentence ko alag line mein likho...",
)

if st.button("Scenes banao", type="secondary"):
    if not script.strip():
        st.warning("Pehle apna script paste karo.")
    else:
        scene_texts = split_scenes(script)

        if len(scene_texts) > 120:
            st.warning("Free server ke liye 120 scenes tak limit rakhi gayi hai.")
            scene_texts = scene_texts[:120]

        st.session_state["scenes"] = [
            {
                "text": item,
                "kw": make_visual_keywords(item),
            }
            for item in scene_texts
        ]

if st.session_state.get("scenes"):
    st.subheader("Automatically prepared scenes")
    st.caption(
        "Keywords automatically banenge; manually edit karne ki zaroorat nahi."
    )
    st.write(f"Total scenes: {len(st.session_state['scenes'])}")

    for index, scene in enumerate(st.session_state["scenes"]):
        with st.container(border=True):
            st.markdown(f"**Scene {index + 1}**")
            st.write(scene["text"])
            st.caption("Automatic visual keywords")
            st.code(scene["kw"], language=None)

    if st.button("Video banao", type="primary"):
        api_key = get_pexels_key()

        if not api_key:
            st.error(
                "Pexels API key nahi mili. Streamlit Secrets mein "
                "PEXELS_KEY add karo."
            )
        else:
            progress = st.progress(0)

            try:
                with st.spinner(
                    "Video ban raha hai. Thoda waqt lag sakta hai..."
                ):
                    output, work_dir = render_video(
                        st.session_state["scenes"],
                        SIZES[video_format],
                        VOICES[voice_label],
                        api_key,
                        progress,
                    )

                st.success("Video ready hai!")
                st.video(output)

                with open(output, "rb") as video_file:
                    st.download_button(
                        "Download MP4",
                        data=video_file.read(),
                        file_name="anz_script_video.mp4",
                        mime="video/mp4",
                    )

            except Exception as error:
                st.error(f"Video generate nahi hua: {error}")
                st.info("Error aaye toh screenshot bhejo.")
                
