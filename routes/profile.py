import os
import secrets
from io import BytesIO
from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, session, current_app, g, flash, jsonify
from PIL import Image, UnidentifiedImageError
from werkzeug.security import generate_password_hash, check_password_hash
from services.db import get_db


profile_bp = Blueprint("profile", __name__)
MAX_AVATAR_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_AVATAR_DIMENSION = 1024


def prepare_avatar_image(image_data):
    try:
        with Image.open(BytesIO(image_data)) as image:
            if image.format not in {"PNG", "JPEG", "GIF"}:
                raise ValueError("Unsupported image format.")
            if image.width * image.height > 16_000_000:
                raise ValueError("Image dimensions are too large.")
            image.seek(0)
            image.thumbnail((MAX_AVATAR_DIMENSION, MAX_AVATAR_DIMENSION))
            if image.format == "JPEG":
                image = image.convert("RGB")
                output_format = "JPEG"
                content_type = "image/jpeg"
                extension = "jpg"
            else:
                image = image.convert("RGBA")
                output_format = "PNG"
                content_type = "image/png"
                extension = "png"
            output = BytesIO()
            image.save(output, format=output_format, optimize=True)
            sanitized = output.getvalue()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("The uploaded file is not a valid image.") from exc

    if len(sanitized) > MAX_AVATAR_UPLOAD_BYTES:
        raise ValueError("The processed image exceeds the 2MB limit.")
    return sanitized, content_type, extension


def store_avatar(user_id, image_data, content_type, extension):
    blob_configured = any(os.getenv(name) for name in (
        "BLOB_STORE_ID",
        "BLOB_READ_WRITE_TOKEN",
        "VERCEL_BLOB_READ_WRITE_TOKEN",
    ))
    if os.getenv("VERCEL") or blob_configured:
        if not blob_configured:
            raise RuntimeError("Connect a public Vercel Blob store before uploading profile pictures.")
        from vercel.blob import sync as blob

        uploaded = blob.put_blob(
            f"profile-avatars/{user_id}/{secrets.token_hex(16)}.{extension}",
            image_data,
            access="public",
            content_type=content_type,
            add_random_suffix=True,
        )
        return uploaded.url

    filename = f"user_{user_id}_{secrets.token_hex(8)}.{extension}"
    upload_dir = os.path.join(current_app.root_path, "static", "uploads", "avatars")
    os.makedirs(upload_dir, exist_ok=True)
    with open(os.path.join(upload_dir, filename), "wb") as avatar_file:
        avatar_file.write(image_data)
    return f"/static/uploads/avatars/{filename}"


@profile_bp.route("/profile", methods=["GET"])
def view_profile():
    if not session.get("user_id"):
        return redirect(url_for("auth.login"))

    user_id = session["user_id"]
    db = get_db()

    # Get user details including new fields
    user = db.execute(
        "SELECT name, email, plan, plan_expiry, email_verified, currency, currency_symbol, profile_picture, auth_provider, created_at, occupation, monthly_income, savings_goal, budget_style, risk_appetite, advice_level FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()

    if not user:
        flash("User not found.", "danger")
        return redirect(url_for("dashboard"))

    # Calculate profile completion percentage
    completion_percentage = 0
    missing_fields = []
    
    if user["name"]:
        completion_percentage += 15
    else:
        missing_fields.append("Display Name")
        
    if user["profile_picture"]:
        completion_percentage += 15
    else:
        missing_fields.append("Profile Picture / Avatar")
        
    if user["occupation"] and user["occupation"].strip() != "":
        completion_percentage += 15
    else:
        missing_fields.append("Occupation")
        
    if user["monthly_income"] and user["monthly_income"] > 0:
        completion_percentage += 15
    else:
        missing_fields.append("Monthly Income")
        
    if user["savings_goal"] and user["savings_goal"] > 0:
        completion_percentage += 15
    else:
        missing_fields.append("Monthly Savings Goal")
        
    if user["risk_appetite"] and user["risk_appetite"].strip() != "":
        completion_percentage += 15
    else:
        missing_fields.append("Risk Appetite Preference")
        
    if user["advice_level"] and user["advice_level"].strip() != "":
        completion_percentage += 10
    else:
        missing_fields.append("AI Advice Level Preference")

    # Get statistics
    total_tx = db.execute("SELECT COUNT(*) FROM transactions WHERE user_id = ?", (user_id,)).fetchone()[0]
    total_income = (
        db.execute("SELECT SUM(amount) FROM transactions WHERE user_id = ? AND transaction_type = 'income'", (user_id,)).fetchone()[0]
        or 0.0
    )
    total_expense = (
        db.execute("SELECT SUM(amount) FROM transactions WHERE user_id = ? AND transaction_type = 'expense'", (user_id,)).fetchone()[0]
        or 0.0
    )
    total_goals = db.execute("SELECT COUNT(*) FROM goals WHERE user_id = ?", (user_id,)).fetchone()[0]
    total_chats = db.execute("SELECT COUNT(*) FROM chat_history WHERE user_id = ?", (user_id,)).fetchone()[0]

    # Predefined avatar options (under static/images/avatars/)
    predefined_avatars = [
        "avatar_1.png",
        "avatar_2.png",
        "avatar_3.png",
        "avatar_4.png",
        "avatar_5.png",
        "avatar_6.png",
    ]

    return render_template(
        "profile.html",
        user=user,
        stats={
            "total_transactions": total_tx,
            "total_income": round(total_income, 2),
            "total_expense": round(total_expense, 2),
            "total_savings": round(total_income - total_expense, 2),
            "total_goals": total_goals,
            "total_chats": total_chats,
        },
        predefined_avatars=predefined_avatars,
        completion_percentage=completion_percentage,
        missing_fields=missing_fields,
    )


@profile_bp.route("/profile/update", methods=["POST"])
def update_profile():
    if not session.get("user_id"):
        return redirect(url_for("auth.login"))

    user_id = session["user_id"]
    name = request.form.get("name", "").strip()
    occupation = request.form.get("occupation", "").strip()
    avatar_choice = request.form.get("avatar_choice", "").strip()

    try:
        monthly_income = float(request.form.get("monthly_income", 0.0) or 0.0)
    except ValueError:
        monthly_income = 0.0

    try:
        savings_goal = float(request.form.get("savings_goal", 0.0) or 0.0)
    except ValueError:
        savings_goal = 0.0

    budget_style = request.form.get("budget_style", "50/30/20").strip()
    risk_appetite = request.form.get("risk_appetite", "Moderate").strip()
    advice_level = request.form.get("advice_level", "Balanced").strip()

    if not name:
        flash("Name cannot be empty.", "danger")
        return redirect(url_for("profile.view_profile"))

    db = get_db()

    # Update Name and all new fields
    db.execute(
        "UPDATE users SET name = ?, occupation = ?, monthly_income = ?, savings_goal = ?, budget_style = ?, risk_appetite = ?, advice_level = ? WHERE id = ?",
        (name, occupation, monthly_income, savings_goal, budget_style, risk_appetite, advice_level, user_id),
    )
    session["user_name"] = name

    # Handle predefined avatar selection
    if avatar_choice:
        valid_avatars = [f"avatar_{i}.png" for i in range(1, 7)]
        if avatar_choice in valid_avatars:
            profile_pic_path = f"/static/images/avatars/{avatar_choice}"
            db.execute("UPDATE users SET profile_picture = ? WHERE id = ?", (profile_pic_path, user_id))

    # Handle file upload
    if "profile_picture_file" in request.files:
        file = request.files["profile_picture_file"]
        if file and file.filename != "":
            image_data = file.stream.read(MAX_AVATAR_UPLOAD_BYTES + 1)
            if len(image_data) > MAX_AVATAR_UPLOAD_BYTES:
                flash("Image file size exceeds the 2MB limit.", "danger")
                return redirect(url_for("profile.view_profile"))
            try:
                sanitized_image, content_type, extension = prepare_avatar_image(image_data)
                profile_pic_path = store_avatar(user_id, sanitized_image, content_type, extension)
            except (ValueError, RuntimeError) as exc:
                flash(str(exc), "danger")
                return redirect(url_for("profile.view_profile"))
            except Exception:
                current_app.logger.exception("Failed to store profile avatar.")
                flash("Unable to save the profile picture. Please try again.", "danger")
                return redirect(url_for("profile.view_profile"))
            db.execute("UPDATE users SET profile_picture = ? WHERE id = ?", (profile_pic_path, user_id))

    db.commit()
    flash("Profile updated successfully.", "success")
    return redirect(url_for("profile.view_profile"))


@profile_bp.route("/profile/remove-avatar", methods=["POST"])
def remove_avatar():
    if not session.get("user_id"):
        return redirect(url_for("auth.login"))

    user_id = session["user_id"]
    db = get_db()
    db.execute("UPDATE users SET profile_picture = NULL WHERE id = ?", (user_id,))
    db.commit()

    flash("Profile picture reset to default.", "success")
    return redirect(url_for("profile.view_profile"))


@profile_bp.route("/profile/change-password", methods=["POST"])
def change_password():
    if not session.get("user_id"):
        return redirect(url_for("auth.login"))

    user_id = session["user_id"]
    db = get_db()

    # Check if user is a standard local login user
    user = db.execute("SELECT password, auth_provider FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user or user["auth_provider"] != "local":
        flash("Password cannot be updated for external accounts.", "danger")
        return redirect(url_for("profile.view_profile"))

    old_password = request.form.get("old_password", "")
    new_password = request.form.get("new_password", "")
    confirm_new_password = request.form.get("confirm_new_password", "")

    if not old_password or not new_password or not confirm_new_password:
        flash("Please complete all password fields.", "danger")
        return redirect(url_for("profile.view_profile"))

    if not check_password_hash(user["password"], old_password):
        flash("Incorrect old password.", "danger")
        return redirect(url_for("profile.view_profile"))

    if new_password != confirm_new_password:
        flash("New passwords do not match.", "danger")
        return redirect(url_for("profile.view_profile"))

    hashed_password = generate_password_hash(new_password)
    db.execute("UPDATE users SET password = ? WHERE id = ?", (hashed_password, user_id))
    db.commit()

    flash("Password updated successfully.", "success")
    return redirect(url_for("profile.view_profile"))
