"""Forms for importing match bundles from the web."""

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from core.models import Guild


MAX_BUNDLE_UPLOAD_BYTES = 128 * 1024 * 1024


class ImportBundleForm(forms.Form):
    """Choose a full match bundle and a local target guild."""

    bundle = forms.FileField(
        label=_('Bundle file'),
        help_text=_('A ZIP, .json.gz or .json match bundle.'),
        widget=forms.ClearableFileInput(attrs={
            'class': 'form-control',
            'accept': '.zip,.json,.gz,application/zip,application/gzip,'
                      'application/json',
        }))
    guild = forms.ModelChoiceField(
        queryset=Guild.objects.none(), required=False,
        label=_('Server'), empty_label=_('Local replay guild'),
        widget=forms.Select(attrs={'class': 'form-select'}),
        help_text=_('Leave empty to import into the local Replays guild.'))
    link_players = forms.BooleanField(
        required=False, label=_('Link local players'),
        help_text=_('Match seats to local accounts by Discord identity.'),
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}))
    allow_version_mismatch = forms.BooleanField(
        required=False,
        label=_('Allow a rules-version mismatch'),
        help_text=_('Import even when this host has a different rules '
                    'version. The replay may not render.'),
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}))

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields['guild']
        assert isinstance(field, forms.ModelChoiceField)
        field.queryset = Guild.objects.order_by('name')

    def clean_bundle(self) -> Any:
        upload = self.cleaned_data['bundle']
        if upload.size is not None and upload.size > MAX_BUNDLE_UPLOAD_BYTES:
            raise forms.ValidationError(
                _('The bundle is larger than the 128 MiB upload limit.'))
        return upload
