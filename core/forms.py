"""Forms used by the server settings page."""

from typing import Any

from crispy_forms.helper import FormHelper
from crispy_forms.layout import Submit
from django import forms
from django.utils.translation import gettext_lazy as _
from django_select2 import forms as select2_forms


class SearchWidget(select2_forms.Select2Widget):  # type: ignore[misc]
    """A searchable picker for a Discord channel or role."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.attrs['style'] = 'width: 100%'


def picker_choices(options: list[dict[str, Any]] | None,
                   current: int | None = None,
                   prefix: str = '#',
                   empty_label: str = '') -> list[tuple[str, str]]:
    """Return choices, retaining a saved value Discord no longer lists."""
    choices = [('', empty_label)] if empty_label else []
    choices.extend((str(option['id']), option['label'])
                   for option in (options or []))
    if current is not None and all(str(current) != value
                                  for value, _label in choices):
        choices.append((str(current), f'{prefix}{current}'))
    return choices


class SettingsForm(forms.Form):
    """A crispy Bootstrap form posting to one settings action."""

    submit_label = _('Save')
    auto_id_prefix = 'settings'

    def __init__(self, *args: Any, action: str = '', **kwargs: Any) -> None:
        kwargs.setdefault('auto_id', f'{self.auto_id_prefix}_%s')
        super().__init__(*args, **kwargs)
        self.helper = FormHelper(self)
        self.helper.form_action = action
        self.helper.form_tag = True
        self.helper.form_class = 'row g-3 align-items-end'
        self.helper.label_class = 'col-md-3 col-lg-2'
        self.helper.field_class = 'col-md-9 col-lg-6'
        self.helper.include_media = False
        self.helper.add_input(
            Submit('save', self.submit_label,
                   css_id=f'{self.auto_id_prefix}_save'))


class ChannelForm(SettingsForm):
    """The channel new matches use."""

    auto_id_prefix = 'channel'
    channel_id = forms.ChoiceField(
        label=_('Channel'),
        widget=SearchWidget(attrs={'data-placeholder':
                                   _('Search a channel')}))

    def __init__(self, *args: Any, options: list[dict[str, Any]] | None = None,
                 current: int | None = None, empty_label: str | None = None,
                 **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields['channel_id']
        assert isinstance(field, forms.ChoiceField)
        field.required = False
        field.choices = picker_choices(
            options, current,
            empty_label=(empty_label if empty_label is not None
                         else str(_('No channel'))))
        self.initial['channel_id'] = (
            str(current) if current is not None else '')


class PingRoleForm(SettingsForm):
    """The role pinged when a match opens."""

    auto_id_prefix = 'ping'
    role_id = forms.ChoiceField(
        label=_('Ping role'),
        widget=SearchWidget(attrs={'data-placeholder': _('Search a role')}))

    def __init__(self, *args: Any, options: list[dict[str, Any]] | None = None,
                 current: int | None = None, empty_label: str | None = None,
                 **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields['role_id']
        assert isinstance(field, forms.ChoiceField)
        field.required = False
        field.choices = picker_choices(
            options, current, '@',
            empty_label=(empty_label if empty_label is not None
                         else str(_('No ping role'))))
        self.initial['role_id'] = (
            str(current) if current is not None else '')


class ThreadForm(SettingsForm):
    """Whether new matches get a game thread."""

    auto_id_prefix = 'thread'
    enabled = forms.BooleanField(
        label=_('Create a thread for new matches'),
        required=False,
        help_text=_('The thread is created under the channel join post and '
                    'is used once the match starts.'))


class PublicDisplayForm(SettingsForm):
    """Whether new matches are served to visitors who are not logged in."""

    auto_id_prefix = 'public'
    enabled = forms.BooleanField(
        label=_('Serve matches to visitors who are not logged in'),
        required=False)


class GameSelectionForm(SettingsForm):
    """Which installed games this server makes available."""

    auto_id_prefix = 'games'
    games = forms.MultipleChoiceField(
        label=_('Available games'),
        widget=forms.CheckboxSelectMultiple,
        choices=(),
        required=False)

    def __init__(self, *args: Any,
                 choices: list[tuple[str, str]] | None = None,
                 **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields['games']
        assert isinstance(field, forms.MultipleChoiceField)
        field.choices = choices or []


class ThreadOverrideForm(SettingsForm):
    """The per-game thread override."""

    auto_id_prefix = 'thread_override'
    enabled = forms.ChoiceField(
        label=_('Game thread'),
        choices=(('', _('Use server default')),
                 ('on', _('Create a thread')),
                 ('off', _('Stay in the channel'))),
        required=False)


class PublicDisplayOverrideForm(SettingsForm):
    """The per-game public display override."""

    auto_id_prefix = 'public_override'
    enabled = forms.ChoiceField(
        label=_('Public display'),
        choices=(('', _('Use server default')),
                 ('on', _('Show to visitors')),
                 ('off', _('Private to the server'))),
        required=False)


def form_errors(form: forms.Form) -> str:
    """Return every reason a form refused to be saved."""
    return ' '.join(str(error) for errors in form.errors.values()
                    for error in errors)
