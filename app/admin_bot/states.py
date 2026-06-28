from aiogram.fsm.state import State, StatesGroup


class OnboardingStates(StatesGroup):
    waiting_channel = State()
    waiting_channel_forward = State()
    waiting_description = State()  # legacy
    setup_description = State()
    setup_watermark = State()
    setup_footer = State()
    setup_slots = State()
    setup_jitter = State()
    reviewing_competitors = State()
    adding_competitor = State()


class ContentStates(StatesGroup):
    choosing_mode = State()
    idea_prompt = State()
    idea_aspect = State()
    reference_post = State()
    manual_text = State()
    manual_media = State()
    editing_text = State()
    editing_button_url = State()
    editing_button_text = State()
    editing_image = State()
    scheduling = State()


class SettingsStates(StatesGroup):
    watermark_upload = State()
    timing_slots = State()
    footer_edit = State()


class AutopilotStates(StatesGroup):
    posts_per_day = State()
    weekdays = State()
    publish_times = State()
    generation_days = State()
    style_confirm = State()
    style_input = State()
    reschedule_time = State()
