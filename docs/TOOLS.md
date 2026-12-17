# MCP tool reference

Generated with `python3 scripts/tool_reference.py`. Required inputs are bold.
See [compatibility](COMPATIBILITY.md) for Free support and live test limits.

## `add_image`

Put an image on the timeline: import the still, place it with a real duration, and optionally position it.

Inputs — **`path`**, `duration_seconds`, `duration_frames`, `track_index`, `record_frame`, `at_playhead`, `create_track`, `pan_percent`, `tilt_percent`, `zoom`, `rotation`, `opacity`

## `add_marker`

Add a timeline marker at the playhead, at frame (offset from timeline start), or at timeline_frame.

Inputs — **`name`**, `note`, `color`, `frame`, `duration`, `timeline_frame`

## `add_track`

Add one or more empty tracks. track_type is video, audio, or subtitle.

Inputs — `track_type`, `count`

## `animate_color_fx`

Animate rainbow hue rotation and a subtle luminance flicker with a bridge-owned Fusion ColorCorrector.

Inputs — **`item_id`**, `rainbow`, `rainbow_cycles`, `tint_strength`, `flicker`, `flicker_amplitude`, `flicker_frequency`, `saturation`, `start_frame`, `end_frame`, `reset`, `timeline_start_frame`, `timeline_end_frame`

## `animate_zoom`

Animate a clip's scale and framing over time (smooth zooms, punch-ins, rebounds, pull-outs, multi-keyframe paths).

Inputs — `item_id`, `start_zoom`, `end_zoom`, `easing`, `direction`, `preset`, `start_frame`, `end_frame`, `target_center_x`, `target_center_y`, `keyframes`, `reset`, `track_index`, `timeline_start_frame`, `timeline_end_frame`

## `append_media`

Append video or audio to the timeline from media pool ids or absolute file paths.

Inputs — `media_ids`, `paths`, `track_index`, `record_frame`, `create_track`, `media_type`

## `apply_blur_effect`

Apply a static or gradual blur to the full frame or a masked region (gaussian, defocus, directional).

Inputs — `item_id`, `blur_type`, `blur_size`, `center_x`, `center_y`, `width`, `height`, `corner_radius`, `soft_edge`, `mask_shape`, `mask_name`, `animate`, `start_blur`, `end_blur`, `start_frame`, `end_frame`, `easing`, `reset`, `track_index`, `keyframes`, `timeline_start_frame`, `timeline_end_frame`

## `apply_silence_cuts`

Remove USER-ACCEPTED silence intervals on a new duplicate timeline, retaining the original.

Inputs — **`marker_ids`**, `name`

## `apply_spotlight_mask`

Apply a static or animated spotlight: dim everything outside a soft mask, with sweep keyframes.

Inputs — `item_id`, `center_x`, `center_y`, `radius`, `width`, `height`, `soft_edge`, `ambient_brightness`, `spotlight_gain`, `shape`, `mask_name`, `keyframes`, `animate`, `expand`, `start_radius`, `end_radius`, `start_frame`, `end_frame`, `easing`, `reset`, `track_index`, `timeline_start_frame`, `timeline_end_frame`

## `bridge_capabilities`

Report Resolve version, transport, API presence and source decoder availability.

Inputs — none

## `change_clip_speed`

Change constant video speed through a bridge-owned Fusion TimeSpeed node.

Inputs — `item_id`, `speed`, `speed_percent`, `slow_down_percent`, `speed_up_percent`, `interpolate_frames`, `reverse`, `method`

## `compare_timelines`

Compare two timelines by unique ID or exact name without changing the active timeline.

Inputs — **`original`**, **`preview`**

## `create_compound_clip`

Create a compound clip combining one or more timeline items into a single container clip.

Inputs — `item_ids`, `item_id`, `name`, `start_timecode`

## `create_timeline`

Create and open a new empty timeline with an exact name.

Inputs — **`name`**

## `delete_clips`

Delete timeline items. Refuses unless the user explicitly approved this destructive action in the current conversation.

Inputs — **`item_ids`**, `ripple`, `user_approved`

## `delete_marker`

Delete the timeline marker at frame (offset from timeline start) or at an absolute timeline_frame.

Inputs — `frame`, `timeline_frame`

## `get_clip_grade`

Inspect color grading nodes, versions, and Fusion compositions on a clip.

Inputs — **`item_id`**

## `get_clip_transform`

Read the current position, scale, rotation, crop, opacity, and blend mode of one timeline item.

Inputs — `item_id`, `track_index`

## `import_media`

Import existing local media files by absolute path into the Media Pool. This does not place them on the timeline.

Inputs — **`paths`**

## `insert_title`

Insert a title at the playhead on the current video track, best effort.

Inputs — `title_name`, `text`, `opacity`

## `inspect_fusion`

Read-only: list a clip's Fusion nodes, their connections, and the bridge effect chain before MediaOut.

Inputs — `item_id`, `track_index`

## `keyframe_clip_saturation`

Animate saturation (e.g. 1.0 full color to 0.0 black and white) with a bridge-owned Fusion node.

Inputs — **`item_id`**, `start_saturation`, `end_saturation`, `start_frame`, `end_frame`, `easing`, `reset`, `timeline_start_frame`, `timeline_end_frame`

## `list_media`

List media pool items recursively with unique ids, bin paths, file paths, frame counts, and durations.

Inputs — `limit`

## `list_render_presets`

List the render presets and formats available in this project, for use with render_current_timeline.

Inputs — none

## `list_timelines`

List every timeline in the open project and identify the current one.

Inputs — none

## `open_page`

Switch the Resolve window to a page so the user can see a change: media, cut, edit, fusion, color, fairlight, or deliver.

Inputs — **`page`**

## `open_timeline`

Open a timeline by unique ID, exact name or one-based index from list_timelines.

Inputs — `name`, `index`, `timeline_id`

## `preview_timeline`

Duplicate and open the active timeline for reviewing edits while retaining the original.

Inputs — `name`

## `project_health`

Inspect active-timeline missing sources, gaps, disabled/locked tracks and clips.

Inputs — `expected_frame_rate`, `expected_width`, `expected_height`

## `project_info`

Return the current project's name, timeline, frame rate, resolution, and timeline count.

Inputs — none

## `render_current_timeline`

Add a render job for the current timeline. Starting the render requires explicit user approval.

Inputs — **`output_dir`**, `name`, `preset`, `start`, `user_approved`

## `render_status`

Report render progress: whether Resolve is rendering, and each job's status, percent and errors.

Inputs — `job_id`

## `resolve_status`

Check how the bridge is connected, plus the Resolve version, open project, and timeline. Always call this first.

Inputs — none

## `review_silence`

Analyze source audio for a clip and place yellow review markers; never deletes clips.

Inputs — `item_id`, `track_index`, `silence_threshold_db`, `min_silence_duration`, `max_duration_seconds`

## `save_project`

Save the current Resolve project.

Inputs — none

## `set_clip_color`

Set a standard Resolve clip color, or pass an empty string to clear it.

Inputs — **`item_id`**, `color`

## `set_clip_enabled`

Enable or disable one timeline item without deleting it.

Inputs — **`item_id`**, **`enabled`**

## `set_clip_grade`

Apply ASC-CDL color grading (saturation, slope/gain, offset/lift, power/gamma) to a clip. Pass saturation=0.0 for black & white.

Inputs — **`item_id`**, `saturation`, `slope`, `offset`, `power`, `node_index`, `reset`

## `set_clip_property`

Set any documented Resolve timeline item property directly. Prefer set_clip_transform for common changes.

Inputs — **`item_id`**, **`property_name`**, **`value`**

## `set_clip_transform`

Position, scale, rotate, fade, crop, or blend one timeline item.

Inputs — **`item_id`**, `pan`, `tilt`, `pan_percent`, `tilt_percent`, `zoom`, `zoom_x`, `zoom_y`, `rotation`, `anchor_x`, `anchor_y`, `opacity`, `composite_mode`, `flip_x`, `flip_y`, `crop_left`, `crop_right`, `crop_top`, `crop_bottom`, `scaling`, `resize_filter`, `dynamic_zoom_ease`, `retime_process`, `motion_estimation`, `track_index`

## `set_playhead`

Move the current timeline playhead. Use HH:MM:SS:FF matching the timeline frame rate.

Inputs — **`timecode`**

## `set_track_name`

Rename one track, for example labelling V2 as Overlays.

Inputs — **`track_index`**, **`name`**, `track_type`

## `split_clip`

Split a normal-speed clip at an absolute frame/timecode after creating a timeline checkpoint.

Inputs — `item_id`, `frame`, `timecode`, `track_index`

## `timeline_audio`

Analyze selected source PCM, excluding Fairlight gain, fades, mute and the timeline mix.

Inputs — `action`, `track_index`, `item_id`, `silence_threshold_db`, `min_silence_duration`, `max_duration_seconds`, `whole_clip`, `lead_offset_ms`, `threshold_db`

## `timeline_frame`

Return a native MCP image of the requested absolute timeline frame or timecode.

Inputs — `timecode`, `frame`, `max_width`, `format`, `mode`

## `timeline_overview`

Inspect stable clip IDs, labels, tracks, ranges and markers before and after edits.

Inputs — `max_items`, `offset`
