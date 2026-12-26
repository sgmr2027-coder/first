from django import forms
from django.contrib.auth import authenticate

from . import correo


class LoginForm(forms.Form):
    def __init__(self, *args, request=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.request = request

    username = forms.CharField(
        label='Usuario',
        max_length=150,
        widget=forms.TextInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': 'Usuario',
            'autocomplete': 'username',
        })
    )
    password = forms.CharField(
        label='Contraseña',
        widget=forms.PasswordInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': 'Contraseña',
            'autocomplete': 'current-password',
        })
    )

    def clean(self):
        cleaned = super().clean()
        username = cleaned.get('username')
        password = cleaned.get('password')
        if username and password:
            user = authenticate(self.request, username=username, password=password)
            if user is None:
                raise forms.ValidationError('Usuario o contraseña incorrectos.')
            if not getattr(user, 'activo', True):
                raise forms.ValidationError('Tu cuenta está desactivada. Contacta al coordinador.')
            cleaned['user'] = user
        return cleaned


class CorreoForm(forms.Form):
    correo = forms.CharField(widget=forms.EmailInput(attrs={
        'class': 'form-control', 'autocomplete': 'email', 'maxlength': correo.LARGO_MAXIMO,
    }))

    def __init__(self, usuario, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario

    def clean_correo(self):
        return correo.validar(self.usuario, self.cleaned_data['correo'])
