from django.contrib import admin

from .models import Debt, LoginCode, Movement, Party, Payment, Product, Profile

for model in (Profile, LoginCode, Party, Product, Movement, Debt, Payment):
    admin.site.register(model)
