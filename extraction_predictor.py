"""Runtime model loading without importing review preparation commands."""


def predictor(model_path):
    import joblib
    from extraction_v2 import predict_joint
    model = joblib.load(model_path)
    return lambda raw: predict_joint(raw, model['vectorizer'], model['heads'])
